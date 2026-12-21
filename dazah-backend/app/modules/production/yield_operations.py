"""按产品查卡、补发、提醒和撤销。发卡命令与定时任务、回调共用配置行锁。"""

import asyncio
from datetime import datetime, timedelta
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid5

import httpx
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import AppException
from app.core.secrets import decrypt_secret
from app.modules.production import yield_cards as cards
from app.modules.production import yield_group as group
from app.modules.production import yield_plans as plans
from app.modules.production.models import YieldCardEvent
from app.modules.production.ws_client import ensure_yield_listener, yield_connected
from app.modules.production.yield_group import Delivery, GroupState, Product
from app.platform.integrations.feishu.auth import FeishuAuth
from app.platform.integrations.feishu.im import (
    build_text_message_content,
    get_feishu_bot_info,
    reply_feishu_message,
)


class YieldCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    action: Literal["check", "trial", "resend", "remind", "cancel"]
    revision: UUID
    request_id: UUID
    batch: str = Field(default="", max_length=64)
    expected_key: str = Field(default="", max_length=64)
    planned_at: datetime | None = None
    reason: str = Field(default="", max_length=200, pattern=r"^[^\x00]*$")


class YieldResult(BaseModel):
    ok: bool
    message: str


class YieldRow(BaseModel):
    batch: str
    tank: str
    status: str
    reason: str
    key: str
    planned_at: datetime | None
    push_at: datetime | None
    sent_at: datetime | None
    expires_at: datetime | None
    last_reminder: datetime | None
    retry_at: datetime | None
    submitted_at: datetime | None
    submitter: str
    quantity: float | None
    reported: bool
    can_send: bool
    resend_block_reason: str
    active: bool


class YieldEventView(BaseModel):
    batch: str
    occurred_at: datetime
    kind: str
    actor: str
    note: str
    tank: str
    environment: str


class YieldRecords(BaseModel):
    revision: UUID | None
    connected: bool
    allowed: bool
    auto_send: bool
    development: bool
    group_suffix: str
    rows: list[YieldRow]
    events: list[YieldEventView]
    more: bool


def _latest(state: GroupState, batch: str) -> tuple[str, Delivery | None]:
    matches = [(k, d) for k, d in state.deliveries.items() if d.batch == batch]
    return next(
        ((k, d) for k, d in reversed(matches) if not d.closed),
        matches[-1] if matches else ("", None),
    )


def _blocked(info: plans.Plans, batch: str, now: datetime) -> str:
    if batch in info.recorded:
        return "已录入"
    if info.blocked:
        return "停产或无排产"
    if batch in info.conflicts:
        return "排产冲突"
    if batch in info.abandoned:
        return "已弃种"
    if batch in info.untimed:
        return "缺少放罐时刻"
    at = info.times.get(batch)
    if not at:
        return "排产已移除"
    if at > now:
        return "未到放罐时间"
    return ""


_RESEND_COOLDOWN = "发卡后 1 分钟内不能重复补发，请稍后刷新"
_EXPLANATIONS = {
    "已录入": "该批已录入产量，无需补发",
    "停产或无排产": "生产线已停产或暂无可用排产",
    "排产冲突": "同一批号有多个放罐时间，请核对排产",
    "已弃种": "该批已登记弃种",
    "缺少放罐时刻": "排产未注明放罐时刻，也未设置默认时刻",
    "排产已移除": "最新排产中没有该批次",
    "未到放罐时间": "未到计划放罐时间",
    "请在平台核对补录": "计划放罐已超过 90 天，请在平台核对补录",
    "未绑定": "请先绑定飞书应用和填报群",
    "环境隔离": "当前环境不允许向该群发卡",
    "早于推送起点": "计划推送时间早于推送起点，未自动发卡",
    "已过期": "已超过填报截止时间",
    "已撤销": "原卡已由人工撤销，详见操作记录",
    "已补发替换": "原卡已由补发的新卡替换",
    "排产已变更": "最新排产与原卡的放罐安排不一致",
    "生产暂停或排产缺失": "发卡后生产暂停或排产缺失",
    "群或应用已更换": "原卡对应的飞书应用或群已更换",
    "已暂停推送": "已关闭自动推送",
}


def _row(
    state: GroupState, info: plans.Plans, batch: str, now: datetime, show: bool
) -> YieldRow:
    key, item = _latest(state, batch)
    plan = info.times.get(batch)
    blocked = _blocked(info, batch, now)
    ready = group.allowed(state)
    binding = (
        ""
        if ready
        else ("未绑定" if not state.app or not state.config.chat_id else "环境隔离")
    )
    active = bool(
        ready
        and item
        and item.message_id
        and not item.closed
        and item.planned_at == plan
        and now <= plans.deadline(item)
        and blocked in ("", "未到放罐时间")
    )
    # 90 天只限制再次发卡，已补发的卡按自己的 7 天截止时间管理。
    outside_window = bool(plan and now - plan > timedelta(days=90))
    cooling_down = bool(
        item and item.sent_at and now - item.sent_at < timedelta(minutes=1)
    )
    resend_block = _EXPLANATIONS.get(blocked or binding, blocked or binding)
    if not resend_block and outside_window:
        resend_block = (
            "已超过 90 天补发范围，请在有效期内使用现有卡片"
            if active
            else _EXPLANATIONS["请在平台核对补录"]
        )
    elif not resend_block and cooling_down:
        resend_block = _RESEND_COOLDOWN
    push = plans.send_at(state, plan) if plan else None
    status = blocked
    if batch in info.recorded:
        status = "已填报" if item and item.status == "已填报" else "平台已录入"
    elif active:
        status = "待填报"
    elif item and item.closed:
        status = item.status or "已关闭"
    elif item and now > plans.deadline(item):
        status = "已过期"
    elif binding:
        status = binding
    elif item and item.message_id and item.planned_at != plan and plan:
        status = "排产已变更"
    elif not blocked and outside_window:
        status = "请在平台核对补录"
    elif not blocked or blocked == "未到放罐时间":
        if item and item.reason:
            status = "发送失败"
        elif not state.auto_send:
            status = "已暂停推送"
        elif push and push < state.enabled_at:
            status = "早于推送起点"
        elif plan and now > plan + plans.VALIDITY:
            status = "已过期"
        else:
            status = "待发送"
    reason = _EXPLANATIONS.get(status, "")
    if item and item.reason and (status == "发送失败" or item.needs_update):
        reason = "。".join(filter(None, [reason, item.reason]))
    return YieldRow(
        batch=batch,
        tank=info.tanks.get(batch, "") or (item.tank if item else ""),
        status=status,
        reason=reason,
        key=key,
        planned_at=plan or (item.planned_at if item else None),
        push_at=push,
        sent_at=item.sent_at if item else None,
        expires_at=plans.deadline(item) if item and item.message_id else None,
        last_reminder=item.last_reminder if item else None,
        retry_at=item.retry_at
        if item and item.attempts < 6 and state.auto_send
        else None,
        submitted_at=item.reported_at if item and show else None,
        submitter=item.submitter if item and show else "",
        quantity=info.recorded.get(batch) if show else None,
        reported=batch in info.recorded,
        can_send=ready and not blocked and not outside_window and not cooling_down,
        resend_block_reason=resend_block,
        active=active,
    )


async def records(
    db: AsyncSession, product: Product, batch: str, show: bool
) -> YieldRecords:
    row = await group.group_row(db, product)
    state = GroupState.model_validate_json(row.value) if row else None
    now = group.beijing_now()
    rows = []
    if state:
        info = await cards.load_plans(db, product, state, now)
        numbers = {b for b, t in info.dates.items() if -7 <= (now - t).days <= 90}
        numbers.update(item.batch for item in state.deliveries.values())
        rows = [_row(state, info, b, now, show) for b in sorted(numbers)]
        rows.sort(key=lambda x: x.planned_at or datetime.min, reverse=True)
    stmt = select(YieldCardEvent).where(
        YieldCardEvent.product == product, YieldCardEvent.is_deleted.is_(False)
    )
    if batch:
        stmt = stmt.where(YieldCardEvent.batch == batch)
    history = list(
        await db.scalars(
            stmt.order_by(
                YieldCardEvent.occurred_at.desc(), YieldCardEvent.id.desc()
            ).limit(101)
        )
    )
    events = [
        YieldEventView(
            batch=i.batch,
            occurred_at=i.occurred_at,
            kind=i.kind,
            actor=i.actor if show or i.kind != "飞书已填报" else "",
            note=i.note if show or i.kind != "飞书已填报" else "",
            tank=i.tank,
            environment=i.environment,
        )
        for i in history[:100]
    ]
    return YieldRecords(
        revision=state.config.revision if state else None,
        connected=bool(
            state
            and state.app
            and group.allowed(state)
            and yield_connected(state.app.app_id)
        ),
        allowed=bool(state and group.allowed(state)),
        auto_send=bool(state and state.auto_send),
        development=not get_settings().is_production,
        group_suffix=state.config.chat_id[-4:] if state else "",
        rows=rows,
        events=events,
        more=len(history) > 100,
    )


async def _check(app_id: str, secret: str, online: bool) -> YieldResult:
    async with asyncio.timeout(8):
        token = await FeishuAuth(app_id, secret).get_token()
        bot = await get_feishu_bot_info(tenant_access_token=token)
    if not bot.ok:
        return YieldResult(ok=False, message="无法获取机器人信息，请核对应用权限")
    name = bot.app_name or "机器人"
    return YieldResult(
        ok=online,
        message=f"{name} 凭据有效，长连接"
        + ("已连接" if online else "未就绪，请稍后重试")
        + "。群收发权限需实际试填验证。",
    )


async def execute(
    db: AsyncSession, product: Product, cmd: YieldCommand, actor: str, user_id: UUID
) -> YieldResult:
    row = await group.group_row(db, product, lock=True)
    if not row:
        raise AppException(409, "请先绑定填报群")
    state = GroupState.model_validate_json(row.value)
    if cmd.revision != state.config.revision:
        raise AppException(409, "配置已变更")
    if not state.app or not group.allowed(state):
        raise AppException(403, "当前环境禁止使用此应用或群")
    app_id = state.app.app_id
    if cmd.action == "trial" and get_settings().APP_ENV != "development":
        raise AppException(403, "仅限开发环境")
    try:
        secret = decrypt_secret(state.app.encrypted_app_secret)
        online = (
            await ensure_yield_listener(app_id, secret)
            if cmd.action != "cancel"
            else False
        )
        if cmd.action == "check":
            return await _check(app_id, secret, online)
        if not online and cmd.action != "cancel":
            return YieldResult(ok=False, message="机器人长连接未就绪，请稍后检测连接")
        if cmd.action == "trial":
            item = await cards.send_trial(
                db,
                product,
                revision=cmd.revision,
                request_id=cmd.request_id,
                batch_no=cmd.batch or None,
            )
            cards.record(db, product, item, "模拟试发", actor=actor, user_id=user_id)
            await db.flush()
            return YieldResult(
                ok=True, message=f"{item.batch} 模拟卡已发送，提交不写入产量"
            )
    except ValueError:
        return YieldResult(
            ok=False, message="无可试填批次或配置有变更，请核对最近七天未录产量的批次"
        )
    except (TimeoutError, RuntimeError, httpx.HTTPError):
        return YieldResult(ok=False, message="飞书请求未确认，请核对应用、群和消息记录")
    if not cmd.batch or not cmd.planned_at:
        raise AppException(422, "请选择批次")
    now = group.beijing_now()
    info = await cards.load_plans(db, product, state, now)
    current = _row(state, info, cmd.batch, now, False)
    if current.key != cmd.expected_key or cmd.planned_at != current.planned_at:
        raise AppException(409, "卡片或排产已更新")
    key, old = _latest(state, cmd.batch)
    request = uuid5(
        NAMESPACE_URL,
        f"{product}:{cmd.revision}:{cmd.batch}:{cmd.action}:{cmd.request_id}",
    ).hex
    if cmd.action == "resend":
        if current.resend_block_reason == _RESEND_COOLDOWN:
            return YieldResult(ok=False, message=current.resend_block_reason)
        if not current.can_send or request in state.deliveries:
            raise AppException(409, "不满足补发条件")
        replacement = cards.create_delivery(cmd.batch, cmd.planned_at, app_id, info)
        replacement.manual_until = now + plans.VALIDITY
        if not await cards.send_one(product, state, request, replacement, secret, now):
            cards.record(
                db, product, replacement, "补发失败", replacement.reason, actor, user_id
            )
            await db.flush()
            return YieldResult(ok=False, message=replacement.reason + "，原卡状态不变")
        if old and not old.closed:
            await cards.close_delivery(
                old, "已补发替换", product, key, secret, db, actor, user_id
            )
        state.deliveries[request] = replacement
        cards.record(db, product, replacement, "手动补发", cmd.reason, actor, user_id)
        message = "补发成功，请使用新卡片"
    elif not old or not current.active:
        raise AppException(409, "卡片已失效")
    elif cmd.action == "cancel":
        if not cmd.reason:
            raise AppException(422, "请填写撤销原因")
        await cards.close_delivery(
            old, "已撤销", product, key, secret, db, actor, user_id
        )
        cards.record(db, product, old, "撤销原因", cmd.reason, actor, user_id)
        message = "已撤销，原卡不可提交"
        if old.needs_update:
            message += "。飞书显示更新失败，系统将重试"
    else:
        if old.last_reminder and now - old.last_reminder < timedelta(minutes=10):
            return YieldResult(ok=False, message="十分钟内已提醒，请稍后再试")
        try:
            async with asyncio.timeout(8):
                token = await FeishuAuth(app_id, secret).get_token()
                reply = await reply_feishu_message(
                    tenant_access_token=token,
                    message_id=old.message_id,
                    msg_type="text",
                    content=build_text_message_content(
                        f"{old.batch} 尚未录入产量，请核对后在原卡填报。"
                    ),
                    uuid=request,
                )
            sent = reply.ok
        except (RuntimeError, ValueError, TimeoutError, httpx.HTTPError):
            sent = False
        if not sent:
            cards.record(db, product, old, "提醒失败", actor=actor, user_id=user_id)
            await db.flush()
            return YieldResult(ok=False, message="提醒未确认，请核对群内回复")
        old.last_reminder = now
        cards.record(db, product, old, "手动提醒", actor=actor, user_id=user_id)
        message = "已在原卡下提醒"
    row.value = state.model_dump_json()
    await db.flush()
    return YieldResult(ok=True, message=message)
