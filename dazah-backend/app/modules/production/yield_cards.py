"""按最新排产发送放罐填报卡片，回调只接受原应用、原群、原消息。"""

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, get_args
from uuid import NAMESPACE_URL, UUID, uuid5

import httpx
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import async_session_factory
from app.core.redis import redis_client
from app.core.secrets import decrypt_secret
from app.modules.production import fermentation_board_service as board
from app.modules.production import yield_plans as plans
from app.modules.production.fermentation_batch_actual_models import (
    FermentationBatchActual,
)
from app.modules.production.models import YieldCardEvent
from app.modules.production.overview_visibility import PRODUCT_NAMES
from app.modules.production.production_stage_access import (
    OVERVIEW,
    overview_product_stages,
)
from app.modules.production.schedule_anomaly_models import ScheduleAnomalyRecord
from app.modules.production.yield_group import (
    Delivery,
    GroupState,
    Product,
    allowed,
    beijing_now,
    group_row,
)
from app.platform.audit.service import record_audit_log
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.public_api import active_feishu_user_with_page_permission
from app.platform.integrations.feishu.auth import FeishuAuth
from app.platform.integrations.feishu.im import (
    build_text_message_content,
    reply_feishu_message,
    send_feishu_message,
    update_feishu_message,
)

logger = logging.getLogger(__name__)
VALIDITY = plans.VALIDITY
PRODUCTS: tuple[Product, ...] = get_args(Product)
FORMAT = "%Y-%m-%d %H:%M"
TRIAL_TTL = 24 * 3600
REMARK_LIMIT = 255


def _trial_key(product: Product, state: GroupState, key: str) -> str:
    # 保留开发环境已发测试卡的键，正式环境独立存放。
    scope = "production:" if get_settings().APP_ENV == "production" else ""
    return f"production:yield:trial:{scope}{product}:{state.config.revision}:{key}"


async def _trial_batches(
    db: AsyncSession, product: Product, state: GroupState, now: datetime
) -> dict[str, datetime]:
    # 试填允许选择启用前已到放罐时间的批次，保留停产、弃种、产量校验。
    window = state.model_copy(
        update={
            "enabled_at": now - VALIDITY,
            "auto_send": True,
            "push_time": None,
            "deliveries": {},
        }
    )
    return await pending_batches(db, product, window, now)


def due_batches(
    product: Product,
    rows: list[list[Any]],
    state: GroupState,
    now: datetime,
    abandoned: list[str],
) -> dict[str, datetime]:
    return plans.eligible(state, now, plans.collect(product, rows, state, abandoned))


async def load_plans(
    db: AsyncSession, product: Product, state: GroupState, now: datetime
) -> plans.Plans:
    archive = await board.load_latest_archive(db, product)
    # 没有可用排产时禁止发卡，但历史发卡批次仍需按台账判定是否已填报。
    info = plans.Plans(blocked=True)
    if archive:
        halted = (await board.get_line_halted_map(db)).get(product, False)
        anomaly = ScheduleAnomalyRecord
        abandoned = await db.scalars(
            select(anomaly.batch_no).where(
                anomaly.product_code == product,
                anomaly.is_deleted.is_(False),
                anomaly.voided_at.is_(None),
                anomaly.anomaly_type == "abandoned",
                anomaly.event_date >= now.date() - timedelta(days=100),
            )
        )
        info = plans.collect(product, archive.rows, state, [b for b in abandoned if b])
        info.blocked = halted
    actual = FermentationBatchActual
    numbers = {b for b, t in info.dates.items() if abs((now - t).days) <= 90} | {
        d.batch for d in state.deliveries.values()
    }
    if numbers:
        actuals = await db.scalars(
            select(actual).where(
                actual.product_code == product,
                actual.batch_no.in_(numbers),
                actual.is_deleted.is_(False),
            )
        )
        for row in actuals:
            if row.yield_kg is not None:
                info.recorded[row.batch_no] = row.yield_kg
            if dumped := getattr(row, "dumped_at", None):
                info.actual_times[row.batch_no] = dumped
    return info


async def pending_batches(
    db: AsyncSession,
    product: Product,
    state: GroupState,
    now: datetime,
    *,
    reminders: dict[str, int] | None = None,
    source: plans.Plans | None = None,
) -> dict[str, datetime]:
    info = source or await load_plans(db, product, state, now)
    due = plans.eligible(state, now, info)
    if reminders is not None and state.auto_send:
        for item in state.deliveries.values():
            if (
                item.message_id
                and not item.closed
                and due.get(item.batch) == item.planned_at
            ):
                level = plans.reminder_level(product, item.batch, info, now)
                if level > item.reminded_hours:
                    reminders[item.batch] = level
    return due


def record(
    db: AsyncSession,
    product: Product,
    item: Delivery,
    kind: str,
    note: str = "",
    actor: str = "系统",
    user_id: UUID | None = None,
) -> None:
    db.add(
        YieldCardEvent(
            product=product,
            batch=item.batch,
            planned_at=item.planned_at,
            occurred_at=beijing_now(),
            kind=kind,
            environment=get_settings().APP_ENV,
            note=note[:500],
            actor=actor[:255],
            created_by=user_id,
            tank=item.tank[:128],
        )
    )


def _plain(text: str) -> dict[str, str]:
    return {"tag": "plain_text", "content": text}


@dataclass(frozen=True)
class YieldReceipt:
    yield_kg: float
    submitter: str
    remark: str = ""


def card(
    product: Product,
    key: str,
    delivery: Delivery,
    status: str = "",
    *,
    receipt: YieldReceipt | None = None,
) -> dict[str, Any]:
    trial = key.startswith("trial_")
    planned = delivery.planned_at.strftime(FORMAT)
    details = f"批号  {delivery.batch}\n计划放罐  {planned}"
    if delivery.tank:
        details += f"\n发酵罐  {delivery.tank}"
    if not status and not trial and not receipt:
        details += f"\n填报截止  {plans.deadline(delivery).strftime(FORMAT)}"
    if receipt is not None:
        status = "测试提交成功" if trial else "产量已录入"
        label = "测试产量" if trial else "放罐产量"
        name = " ".join(receipt.submitter.split()) or "未设置姓名"
        details += f"\n{label}  {receipt.yield_kg:,.2f} kg\n提交人  {name}"
        if delivery.reported_at:
            details += f"\n提交时间  {delivery.reported_at.strftime(FORMAT)}"
        if receipt.remark:
            details += f"\n备注  {receipt.remark}"
    elements: list[dict[str, Any]] = [{"tag": "div", "text": _plain(details)}]
    if not status:
        elements.append(
            {
                "tag": "form",
                "name": "yield_form",
                "elements": [
                    {
                        "tag": "input",
                        "name": "dumped_at",
                        "required": True,
                        "label": _plain("实际放罐时间（北京时间）"),
                        "default_value": ""
                        if delivery.sent_at and delivery.sent_at < delivery.planned_at
                        else planned,
                        "placeholder": _plain("YYYY-MM-DD HH:mm"),
                    },
                    {
                        "tag": "input",
                        "name": "yield_kg",
                        "required": True,
                        "label": _plain(
                            "测试产量（kg）" if trial else "放罐产量（kg）"
                        ),
                        "placeholder": _plain("最多两位小数"),
                    },
                    {
                        "tag": "input",
                        "name": "remark",
                        "required": False,
                        "label": _plain("备注（选填）"),
                        "placeholder": _plain(
                            "仅在群内展示，请填写模拟内容"
                            if trial
                            else "同步到批次产量的备注栏"
                        ),
                        "max_length": REMARK_LIMIT,
                    },
                    {
                        "tag": "button",
                        "type": "primary",
                        "name": "submit_yield",
                        "text": _plain("确认提交产量"),
                        "form_action_type": "submit",
                        "confirm": {
                            "title": _plain("确认录入产量？"),
                            "text": _plain(
                                f"请核对 {delivery.batch} 的时间和产量。"
                                "填写的备注将在群内显示。提交后群内无法修改。"
                            ),
                        },
                        "behaviors": [
                            {
                                "type": "callback",
                                "value": {"yield_card": key, "product": product},
                            }
                        ],
                    },
                ],
            }
        )
    title = f"{PRODUCT_NAMES[product]} · {status or '放罐产量填报'}"
    if not trial and get_settings().APP_ENV == "development":
        title = "【开发测试】" + title
    if trial:
        title = "【模拟测试】" + title
        elements[0]["text"]["content"] += (
            "\n测试已完成，未写入正式产量。"
            if status
            else "\n请填写模拟数值，最长有效 24 小时。"
            "提交结果在群内展示，不计入正式产量和日报。"
        )
        if not status:
            button = elements[1]["elements"][-1]
            button["text"] = _plain("提交测试")
            button["confirm"] = {
                "title": _plain("确认提交测试？"),
                "text": _plain(
                    f"{delivery.batch} 仅作试填，不计入正式产量。"
                    "测试产量、提交人、时间和备注将在群内展示。"
                ),
            }
    return {
        "schema": "2.0",
        "config": {"enable_forward": False, "update_multi": True},
        "header": {
            "title": _plain(title),
            "template": "orange" if trial else ("grey" if status else "blue"),
        },
        "body": {"elements": elements},
    }


async def send_trial(
    db: AsyncSession,
    product: Product,
    *,
    revision: UUID,
    request_id: UUID,
    batch_no: str | None = None,
    actor: str = "系统",
    user_id: UUID | None = None,
) -> Delivery:
    """按当前环境的群绑定试发一条，测试卡只进入独立缓存和操作记录。"""
    row = await group_row(db, product)
    if not row:
        raise ValueError("缺少产量群或应用")
    state = GroupState.model_validate_json(row.value)
    app = state.app
    if not app:
        raise ValueError("缺少产量填报应用")
    if state.config.revision != revision or not state.config.chat_id:
        raise ValueError("填报群配置已变更")
    if not allowed(state):
        raise ValueError("当前环境不允许向该群发卡")
    key = "trial_" + request_id.hex
    cache = _trial_key(product, state, key)
    async with asyncio.timeout(3):
        previous = await redis_client.get(cache)
    if previous:
        return Delivery.model_validate_json(previous)
    batches = await _trial_batches(db, product, state, beijing_now())
    if not batches:
        raise ValueError("近期无可试填的放罐批次")
    batch, planned = max(batches.items(), key=lambda pair: (pair[1], pair[0]))
    if batch_no:
        if batch_no not in batches:
            raise ValueError("当前批次不可试填")
        batch, planned = batch_no, batches[batch_no]
    item = Delivery(
        batch=batch, planned_at=planned, app_id=app.app_id, sent_at=beijing_now()
    )
    async with asyncio.timeout(20):
        token = await FeishuAuth(
            app.app_id, decrypt_secret(app.encrypted_app_secret)
        ).get_token()
        result = await send_feishu_message(
            tenant_access_token=token,
            receive_id_type="chat_id",
            receive_id=state.config.chat_id,
            msg_type="interactive",
            content=json.dumps(card(product, key, item), ensure_ascii=False),
            uuid=uuid5(NAMESPACE_URL, cache).hex,
        )
    if not result.ok or not result.message_id:
        raise RuntimeError(f"试填卡发送失败 code={result.code}")
    item.message_id = result.message_id
    async with asyncio.timeout(3):
        if not await redis_client.set(
            cache, item.model_dump_json(), ex=TRIAL_TTL, nx=True
        ):
            raise RuntimeError("试填卡状态未确认")
    record(db, product, item, "模拟试发", actor=actor, user_id=user_id)
    return item


async def _remind(
    item: Delivery, product: Product, secret: str, key: str, hours: int
) -> None:
    """按原卡和提醒档位去重。提醒失败不占用首发或关闭卡片的重试次数。"""
    if hours <= item.reminded_hours or hours < item.reminder_target_hours:
        return
    if hours != item.reminder_target_hours:
        item.reminder_target_hours = hours
        item.reminder_attempts = 0
    if item.reminder_attempts >= 3:
        return
    item.reminder_attempts += 1
    title = "产量填报预警" if hours == board.YIELD_ENTRY_WARN_HOURS else "产量填报提醒"
    content = build_text_message_content(
        f"【{title}】{PRODUCT_NAMES[product]} · {item.batch}\n"
        f"按看板计算，产量已超过 {hours} 小时未录入。"
        "请核对后在原卡片或生产管理平台填报。"
    )
    async with asyncio.timeout(8):
        token = await FeishuAuth(item.app_id, secret).get_token()
        result = await reply_feishu_message(
            tenant_access_token=token,
            message_id=item.message_id,
            msg_type="text",
            content=content,
            uuid=uuid5(NAMESPACE_URL, f"production:yield:remind:{key}:{hours}").hex,
        )
    if result.ok:
        item.reminded_hours = hours
    else:
        logger.warning(
            "产量提醒失败 product=%s hours=%s code=%s", product, hours, result.code
        )


def failure(code: int | None) -> str:
    hint = {
        230002: "机器人不在群内，请检查群绑定",
        230001: "消息参数错误",
        99991672: "飞书应用缺少权限",
        230020: "发送频率过高",
    }.get(code or 0, "飞书调用失败")
    return f"{hint}（{code}）" if code else hint


async def sync_closed(item: Delivery, product: Product, key: str, secret: str) -> bool:
    if not item.message_id:
        return True
    try:
        async with asyncio.timeout(8):
            token = await FeishuAuth(item.app_id, secret).get_token()
            result = await update_feishu_message(
                tenant_access_token=token,
                message_id=item.message_id,
                content=json.dumps(
                    card(product, key, item, item.status), ensure_ascii=False
                ),
            )
            return bool(result.ok)
    except (TimeoutError, RuntimeError, ValueError, httpx.HTTPError):
        logger.warning("飞书更新产量卡片失败 product=%s", product)
        return False


async def close_delivery(
    item: Delivery,
    status: str,
    product: Product,
    key: str,
    secret: str,
    db: AsyncSession | None,
    actor: str = "系统",
    actor_id: UUID | None = None,
) -> None:
    item.status = status
    item.closed = True
    item.attempts = 0
    item.retry_at = None
    item.reason = ""
    if db is not None:
        record(db, product, item, status, actor=actor, user_id=actor_id)
    item.needs_update = not await sync_closed(item, product, key, secret)
    if item.needs_update:
        item.reason = "原消息更新失败，已禁止提交"
        if db is not None:
            record(db, product, item, "更新失败", item.reason)


async def retire_binding(db: AsyncSession, product: Product, state: GroupState) -> None:
    for key, item in state.deliveries.items():
        if not item.closed:
            if state.app and allowed(state):
                try:
                    secret = decrypt_secret(state.app.encrypted_app_secret)
                except RuntimeError:
                    secret = ""
                if secret:
                    await close_delivery(
                        item, "群或应用已更换", product, key, secret, db
                    )
                    continue
            record(db, product, item, "绑定已解除", "未更新原消息")


def create_delivery(
    batch: str, planned: datetime, app_id: str, info: plans.Plans | None
) -> Delivery:
    item = Delivery(batch=batch, planned_at=planned, app_id=app_id)
    if info:
        item.tank = info.tanks.get(batch, "")
        item.use_default = batch in info.defaults
    return item


async def send_one(
    product: Product,
    state: GroupState,
    key: str,
    item: Delivery,
    secret: str,
    now: datetime,
) -> bool:
    item.attempts += 1
    item.sent_at = now
    try:
        async with asyncio.timeout(8):
            token = await FeishuAuth(item.app_id, secret).get_token()
            result = await send_feishu_message(
                tenant_access_token=token,
                receive_id_type="chat_id",
                receive_id=state.config.chat_id,
                msg_type="interactive",
                content=json.dumps(card(product, key, item), ensure_ascii=False),
                uuid=key,
            )
        if result.ok and result.message_id:
            item.message_id = result.message_id
            item.attempts = 0
            item.retry_at = None
            item.reason = ""
            item.status = "待填报"
            return True
        item.reason = failure(result.code)
    except (TimeoutError, RuntimeError, ValueError, httpx.HTTPError) as exc:
        item.reason = f"发送未确认（{type(exc).__name__}），请核对群消息"
    item.sent_at = None
    item.status = "发送失败"
    if item.attempts >= 3:
        item.retry_at = now + timedelta(minutes=30)
    logger.warning("产量群卡片投递失败 product=%s reason=%s", product, item.reason)
    return False


async def deliver(
    state: GroupState,
    product: Product,
    app_id: str,
    secret: str,
    now: datetime,
    pending: dict[str, datetime],
    *,
    reminders: dict[str, int] | None = None,
    info: plans.Plans | None = None,
    db: AsyncSession | None = None,
) -> None:
    """同一产品配置行锁内先关闭失效卡，再生成新一代卡片。"""
    deliveries = state.deliveries
    if info:
        for b in info.conflicts.difference(info.recorded):
            if b not in info.times or abs(now - info.times[b]) > VALIDITY:
                continue
            if db is not None and not any(
                d.batch == b
                and (
                    not d.closed
                    or d.status == "排产冲突"
                    or (d.status == "已撤销" and d.planned_at == info.times[b])
                )
                for d in deliveries.values()
            ):
                conflict = create_delivery(b, info.times[b], app_id, info)
                conflict.closed = True
                conflict.status = "排产冲突"
                deliveries[
                    uuid5(NAMESPACE_URL, f"conflict:{product}:{b}:{info.times[b]}").hex
                ] = conflict
                record(db, product, conflict, "排产冲突", "同批号有多个放罐时间")
    for key, item in list(deliveries.items()):
        expired = now > plans.deadline(item)
        if not item.closed:
            status = ""
            if info and item.batch in info.recorded:
                status = "平台已录入"
                item.quantity = info.recorded[item.batch]
            elif expired:
                status = "已过期"
            elif pending.get(item.batch) != item.planned_at:
                if info and info.blocked:
                    status = "生产暂停或排产缺失"
                elif info and item.batch in info.conflicts:
                    status = "排产冲突"
                elif info and item.batch in info.abandoned:
                    status = "已弃种"
                elif not state.auto_send and not item.message_id:
                    continue
                else:
                    status = "排产已变更"
            if status:
                await close_delivery(item, status, product, key, secret, db)
        elif item.needs_update and item.attempts < 3:
            item.attempts += 1
            item.needs_update = not await sync_closed(item, product, key, secret)
            if not item.needs_update:
                item.reason = ""
                if db is not None:
                    record(db, product, item, "原卡更新成功")
        if expired and (not item.needs_update or item.attempts >= 3):
            del deliveries[key]
    for batch, planned in pending.items():
        history = [
            (k, d)
            for k, d in deliveries.items()
            if d.batch == batch and d.planned_at == planned and d.app_id == app_id
        ]
        current = next(((k, d) for k, d in reversed(history) if not d.closed), None)
        if current:
            key, item = current
        else:
            if any(d.status == "已撤销" for _, d in history):
                continue
            if not state.auto_send or (
                history
                and history[-1][1].status
                not in {"排产已变更", "生产暂停或排产缺失", "排产冲突", "已弃种"}
            ):
                continue
            identity = (
                f"production:{product}:{state.config.revision}:"
                f"{app_id}:{batch}:{planned}"
            )
            key = uuid5(
                NAMESPACE_URL, identity + (f":{len(history)}" if history else "")
            ).hex
            item = create_delivery(batch, planned, app_id, info)
            deliveries[key] = item
        if not state.auto_send:
            continue
        if item.message_id:
            if reminders and batch in reminders:
                before = item.reminded_hours
                previous_attempts = (item.reminder_target_hours, item.reminder_attempts)
                try:
                    await _remind(item, product, secret, key, reminders[batch])
                except (TimeoutError, RuntimeError, ValueError, httpx.HTTPError) as exc:
                    logger.warning(
                        "群提醒失败 product=%s error=%s", product, type(exc).__name__
                    )
                if item.reminded_hours > before:
                    item.last_reminder = now
                    if db is not None:
                        record(
                            db, product, item, "自动提醒", f"{item.reminded_hours} 小时"
                        )
                elif db is not None and previous_attempts != (
                    item.reminder_target_hours,
                    item.reminder_attempts,
                ):
                    record(db, product, item, "提醒失败")
            continue
        if item.attempts >= 6 or (item.retry_at and now < item.retry_at):
            continue
        success = await send_one(product, state, key, item, secret, now)
        if db is not None:
            record(
                db, product, item, "自动发送" if success else "发送失败", item.reason
            )


async def process_product(
    db: AsyncSession, product: Product, now: datetime, active: set[str]
) -> None:
    from app.modules.production.ws_client import ensure_yield_listener

    row = await group_row(db, product, lock=True)
    if not row:
        return
    state = GroupState.model_validate_json(row.value)
    if not allowed(state):
        return
    app = state.app
    if not app:
        return
    secret = decrypt_secret(app.encrypted_app_secret)
    active.add(app.app_id)
    if not secret or not await ensure_yield_listener(app.app_id, secret):
        return
    reminders: dict[str, int] = {}
    info = await load_plans(db, product, state, now)
    pending = await pending_batches(
        db, product, state, now, reminders=reminders, source=info
    )
    await deliver(
        state,
        product,
        app.app_id,
        secret,
        now,
        pending,
        reminders=reminders,
        info=info,
        db=db,
    )
    row.value = state.model_dump_json()
    await db.commit()


async def run_yield_cards() -> None:
    from app.modules.production.ws_client import prune_yield_listeners

    active: set[str] = set()
    for product in PRODUCTS:
        try:
            async with async_session_factory() as db:
                await process_product(db, product, beijing_now(), active)
        except Exception as exc:
            logger.error(
                "产量填报调度失败 product=%s error=%s", product, type(exc).__name__
            )
    await prune_yield_listeners(active)


class _Context(BaseModel):
    open_chat_id: str
    open_message_id: str


class _Operator(BaseModel):
    union_id: str | None = None
    user_id: str | None = None


class _ActionValue(BaseModel):
    product: Product
    yield_card: str = Field(pattern=r"^(?:trial_)?[a-f0-9]{32}$")


class _Action(BaseModel):
    value: _ActionValue
    form_value: dict[str, str | None]


class _Event(BaseModel):
    action: _Action
    context: _Context
    operator: _Operator


def _error(message: str) -> dict[str, Any]:
    return {"toast": {"type": "error", "content": message}}


async def submit(db: AsyncSession, app_id: str, event: _Event) -> dict[str, Any]:
    value = event.action.value
    product, key = value.product, value.yield_card
    expired = _error("该卡片已失效，未匹配到当前应用和群的发送记录，请核对最新卡片")
    row = await group_row(db, product, lock=True)
    if not row:
        return expired
    state = GroupState.model_validate_json(row.value)
    if not allowed(state):
        return expired
    trial = key.startswith("trial_")
    if trial:
        expired = _error("测试卡已失效，请核对当前填报群或重新试发")
        cached = await redis_client.get(_trial_key(product, state, key))
        item = Delivery.model_validate_json(cached) if cached else None
    else:
        item = state.deliveries.get(key)
    if (
        not item
        or not item.message_id
        or item.app_id != app_id
        or item.message_id != event.context.open_message_id
        or not state.config.chat_id
        or state.config.chat_id != event.context.open_chat_id
    ):
        return expired
    app = state.app
    if not app or app.app_id != app_id:
        return expired
    if item.closed:
        return _error(f"该卡片已失效（{item.status or '已关闭'}），请核对最新记录")
    if trial and (
        not item.sent_at or beijing_now() >= item.sent_at + timedelta(seconds=TRIAL_TTL)
    ):
        return expired
    if not trial and beijing_now() > plans.deadline(item):
        return _error("该卡片已失效，超过填报截止时间，请在平台补录或补发")
    user = await active_feishu_user_with_page_permission(
        db,
        union_id=event.operator.union_id,
        user_id=event.operator.user_id,
        page_key=OVERVIEW,
        permission="operate",
    )
    if not user or (
        user.role != "admin"
        and not overview_product_stages(
            await PagePermissionService().effective_grants(db, user=user),
            product,
            "operate",
        )[0]
    ):
        return _error("请绑定平台账号并确认该产品的发酵产量录入权限")
    now = beijing_now()
    if trial:
        pending = await _trial_batches(db, product, state, now)
        if pending.get(item.batch) != item.planned_at:
            return _error("测试卡已失效，请核对排产或重新试发")
    else:
        info = await load_plans(db, product, state, now)
        if item.batch in info.recorded:
            return _error("该卡片已失效，平台已录入产量，请核对批次产量")
        if info.blocked:
            return _error("该卡片已失效，生产暂停或没有可用排产")
        if item.batch in info.abandoned:
            return _error("该卡片已失效，该批已登记弃种")
        if item.batch in info.conflicts:
            return _error("该卡片已失效，同一批号存在多个放罐时间，请核对排产")
        if plans.eligible(state, now, info).get(item.batch) != item.planned_at:
            return _error("该卡片已失效，排产安排已变更，请核对最新记录")
    form = event.action.form_value
    amount = (form.get("yield_kg") or "").strip()
    if not re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,2})?", amount):
        return _error("请输入非负产量，最多两位小数")
    remark = (form.get("remark") or "").strip()
    if len(remark) > REMARK_LIMIT:
        return _error(f"备注不能超过 {REMARK_LIMIT} 个字")
    if "\x00" in remark:
        return _error("备注包含无效字符，请检查后重试")
    try:
        dumped_at = datetime.strptime((form.get("dumped_at") or "").strip(), FORMAT)
    except ValueError:
        return _error("请按 YYYY-MM-DD HH:mm 填写实际放罐时间")
    if dumped_at > now or abs(dumped_at - item.planned_at) > VALIDITY:
        return _error("请核对实际放罐时间，超出范围请在平台录入")
    model = FermentationBatchActual
    actual = await db.scalar(
        select(model)
        .where(
            model.product_code == product,
            model.batch_no == item.batch,
            model.is_deleted.is_(False),
        )
        .with_for_update()
    )
    if actual and actual.yield_kg is not None:
        return _error("该批次已录入产量，卡片已失效")
    if actual and actual.dumped_at and actual.dumped_at != dumped_at:
        return _error(
            f"已有实际放罐时刻 {actual.dumped_at.strftime(FORMAT)}，请在平台核对后录入"
        )
    if actual and actual.inoculated_at and dumped_at < actual.inoculated_at:
        return _error("放罐时间不得早于移种时间")
    item.closed = True
    item.status = "模拟提交" if trial else "已填报"
    item.reported_at = now
    receipt = YieldReceipt(
        yield_kg=float(amount), submitter=user.name or "未设置姓名", remark=remark
    )
    if trial:
        # 回执只发回原卡，缓存和操作记录均不保存测试数值、备注。
        record(
            db, product, item, "模拟提交", "未写入正式产量", receipt.submitter, user.id
        )
        await db.flush()
        if not await redis_client.set(
            _trial_key(product, state, key),
            item.model_dump_json(),
            xx=True,
            keepttl=True,
        ):
            await db.rollback()
            return expired
        await db.commit()
        return {
            "toast": {"type": "success", "content": "测试提交成功，未写入正式产量"},
            "card": {"type": "raw", "data": card(product, key, item, receipt=receipt)},
        }
    item.submitter = receipt.submitter
    item.quantity = receipt.yield_kg
    record(
        db,
        product,
        item,
        "飞书已填报",
        f"{amount} kg，实际放罐 {dumped_at.strftime(FORMAT)}",
        item.submitter,
        user.id,
    )
    row.value = state.model_dump_json()
    await record_audit_log(
        db,
        action="production.yield_group.submit",
        user_id=user.id,
        resource_type="production.fermentation_batch_actual",
        extra={"product": product, "batch_no": item.batch, "delivery": key},
    )
    # 旧卡没有备注字段，留空也保留平台上已有的批次备注。
    provided_fields = {"yield_kg", "dumped_at", "dump_date"}
    if remark:
        provided_fields.add("remark")
    await board.upsert_batch_actual(
        db,
        product_code=product,
        batch_no=item.batch,
        created_by=user.id,
        yield_kg=receipt.yield_kg,
        only_if_unrecorded=True,
        dumped_at=dumped_at,
        dump_date=dumped_at.date(),
        remark=remark or None,
        provided_fields=provided_fields,
    )
    return {
        "toast": {"type": "success", "content": "产量已保存"},
        "card": {"type": "raw", "data": card(product, key, item, receipt=receipt)},
    }


async def handle_callback(app_id: str, envelope: dict[str, Any]) -> dict[str, Any]:
    header = envelope.get("header")
    if not isinstance(header, dict) or header.get("app_id") != app_id:
        return _error("应用不匹配")
    try:
        event = _Event.model_validate(envelope.get("event"))
    except ValidationError:
        return _error("无法识别填报卡片")
    try:
        async with asyncio.timeout(2.5), async_session_factory() as db:
            return await submit(db, app_id, event)
    except (IntegrityError, board.YieldAlreadyRecordedError):
        return _error("批次记录有变动，请核对后再试")
    except Exception as exc:
        logger.error("产量填报回调失败 error=%s", type(exc).__name__)
        return _error("提交结果未确认，请先核对平台记录")
