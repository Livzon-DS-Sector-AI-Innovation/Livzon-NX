"""按最新排产发送放罐填报卡片，回调只接受原应用、原群、原消息。"""

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any, get_args
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import async_session_factory
from app.core.redis import redis_client
from app.core.secrets import decrypt_secret
from app.modules.production import fermentation_board_service as board
from app.modules.production import schedule_planned_events as plan
from app.modules.production.fermentation_batch_actual_models import (
    FermentationBatchActual,
)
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
VALIDITY = timedelta(days=7)
PRODUCTS: tuple[Product, ...] = get_args(Product)
FORMAT = "%Y-%m-%d %H:%M"
TRIAL_TTL = 24 * 3600
REMARK_LIMIT = 255


def _trial_key(product: Product, state: GroupState, key: str) -> str:
    return f"production:yield:trial:{product}:{state.config.revision}:{key}"


async def _trial_batches(
    db: AsyncSession, product: Product, state: GroupState, now: datetime
) -> dict[str, datetime]:
    # 试填允许选择启用前已到放罐时间的批次，保留停产、弃种、产量校验。
    window = state.model_copy(
        update={
            "enabled_at": now - VALIDITY,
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
    """按北京时间决定何时发卡，返回原计划放罐时间供卡片和回调核对。"""
    default = (
        time.fromisoformat(state.config.default_time)
        if state.config.default_time
        else None
    )
    push = time.fromisoformat(state.push_time) if state.push_time else None
    sent = {
        (item.batch, item.planned_at)
        for item in state.deliveries.values()
        if item.message_id and not item.closed
    }
    result: dict[str, datetime] = {}
    skipped: set[str] = set()
    for event in plan.planned_dumps(product, rows):
        at = event.planned_time or default
        if at is None or not event.batch_no or len(event.batch_no) > 64:
            continue
        if product in ("LV", "MV") and not event.batch_no.startswith(product + "-"):
            continue
        planned = datetime.combine(event.planned_date, at)
        if planned < now - VALIDITY or event.planned_date > now.date():
            continue
        batch = (
            board.composite_batch_no_required(rows, product, event.batch_no)
            or event.batch_no
        )
        # 推送时间只约束首次发送。改时间后，仍按原批号和计划时间核对已发卡。
        push_at = datetime.combine(event.planned_date, push) if push else planned
        if not state.enabled_at <= push_at <= now and (batch, planned) not in sent:
            continue
        if any(plan.batch_matches(p, event.batch_no) for p in abandoned):
            skipped.add(batch)
        result[batch] = planned
    return {batch: at for batch, at in result.items() if batch not in skipped}


async def pending_batches(
    db: AsyncSession,
    product: Product,
    state: GroupState,
    now: datetime,
    *,
    reminders: dict[str, int] | None = None,
) -> dict[str, datetime]:
    archive = await board.load_latest_archive(db, product)
    if not archive or (await board.get_line_halted_map(db)).get(product):
        return {}
    anomaly = ScheduleAnomalyRecord
    abandoned = await db.scalars(
        select(anomaly.batch_no).where(
            anomaly.product_code == product,
            anomaly.is_deleted.is_(False),
            anomaly.voided_at.is_(None),
            anomaly.anomaly_type == "abandoned",
            anomaly.event_date >= now.date() - timedelta(days=67),
        )
    )
    due = due_batches(product, archive.rows, state, now, [n for n in abandoned if n])
    if due:
        actual = FermentationBatchActual
        actuals = await db.scalars(
            select(actual).where(
                actual.product_code == product,
                actual.batch_no.in_(due),
                actual.is_deleted.is_(False),
            )
        )
        dumped_at = {}
        for row in actuals:
            if row.yield_kg is not None:
                due.pop(row.batch_no, None)
            else:
                dumped_at[row.batch_no] = row.dumped_at
        if reminders is not None:
            waiting = {
                item.batch: dumped_at.get(item.batch)
                for item in state.deliveries.values()
                if item.message_id
                and not item.closed
                and item.reminded_hours < board.YIELD_ENTRY_WARN_HOURS
                and due.get(item.batch) == item.planned_at
            }
            if waiting:
                reminders.update(
                    board.current_yield_alerts(archive.rows, product, now, waiting)
                )
    return due


def _plain(text: str) -> dict[str, str]:
    return {"tag": "plain_text", "content": text}


@dataclass(frozen=True)
class YieldReceipt:
    yield_kg: float
    submitter: str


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
    if receipt is not None and not trial:
        status = "产量已录入"
        name = " ".join(receipt.submitter.split()) or "未设置姓名"
        details += f"\n放罐产量  {receipt.yield_kg:,.2f} kg\n提交人  {name}"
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
                        "default_value": planned,
                        "placeholder": _plain("YYYY-MM-DD HH:mm"),
                    },
                    {
                        "tag": "input",
                        "name": "yield_kg",
                        "required": True,
                        "label": _plain("放罐产量（kg）"),
                        "placeholder": _plain("最多两位小数"),
                    },
                    {
                        "tag": "input",
                        "name": "remark",
                        "required": False,
                        "label": _plain("备注（选填）"),
                        "placeholder": _plain(
                            "仅供试填，不保存" if trial else "同步到批次产量的备注栏"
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
                                "提交后群内无法修改。"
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
    if trial:
        title = "【模拟测试】" + title
        elements[0]["text"]["content"] += (
            "\n测试已完成，未写入正式产量。"
            if status
            else "\n请填写模拟数值。提交仅验证流程，不计入正式产量。"
        )
        if not status:
            button = elements[1]["elements"][-1]
            button["text"] = _plain("提交测试")
            button["confirm"] = {
                "title": _plain("确认提交测试？"),
                "text": _plain(f"{delivery.batch} 仅作试填，不会保存正式产量。"),
            }
    return {
        "schema": "2.0",
        "config": {"enable_forward": False, "update_multi": True},
        "header": {
            "title": _plain(title),
            "template": "grey" if status else ("orange" if trial else "blue"),
        },
        "body": {"elements": elements},
    }


async def send_trial(
    db: AsyncSession, product: Product, *, revision: UUID, request_id: UUID
) -> Delivery:
    """仅供开发环境显式试发一条。消息绑定独立缓存，绝不进入正式调度队列。"""
    if get_settings().APP_ENV != "development":
        raise RuntimeError("试填仅在开发环境允许")
    row = await group_row(db, product)
    if not row:
        raise ValueError("缺少产量群或应用")
    state = GroupState.model_validate_json(row.value)
    app = state.app
    if not app:
        raise ValueError("缺少产量填报应用")
    if state.config.revision != revision or not state.config.chat_id:
        raise ValueError("填报群配置已变更")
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
    item = Delivery(batch=batch, planned_at=planned, app_id=app.app_id)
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
            uuid=request_id.hex,
        )
    if not result.ok or not result.message_id:
        raise RuntimeError(f"试填卡发送失败 code={result.code}")
    item.message_id = result.message_id
    async with asyncio.timeout(3):
        await redis_client.set(cache, item.model_dump_json(), ex=TRIAL_TTL, nx=True)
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


async def deliver(
    state: GroupState,
    product: Product,
    app_id: str,
    secret: str,
    now: datetime,
    pending: dict[str, datetime],
    *,
    reminders: dict[str, int] | None = None,
) -> None:
    """配置行持锁期间按确定性 UUID 去重。失败仅在后续轮次重试，限制尝试次数。"""
    deliveries = state.deliveries
    # 仅推送时间调整也会更新配置版本，沿用同一放罐计划的消息标识去重。
    existing = {
        (item.batch, item.planned_at): key
        for key, item in deliveries.items()
        if item.app_id == app_id
    }
    active = set()
    for batch, planned in pending.items():
        key = existing.get((batch, planned))
        if not key:
            identity = f"production:{product}:{state.config.revision}:{app_id}"
            key = uuid5(NAMESPACE_URL, f"{identity}:{batch}:{planned}").hex
        active.add(key)
        deliveries.setdefault(
            key, Delivery(batch=batch, planned_at=planned, app_id=app_id)
        )
    for key, item in list(deliveries.items()):
        if item.planned_at < now - VALIDITY:
            del deliveries[key]
            continue
        if item.app_id != app_id or item.closed or item.attempts >= 3:
            continue
        closing = key not in active
        if closing and not item.message_id:
            continue
        try:
            if not closing and item.message_id:
                if reminders and item.batch in reminders:
                    await _remind(item, product, secret, key, reminders[item.batch])
                continue
            item.attempts += 1
            async with asyncio.timeout(8):
                token = await FeishuAuth(app_id, secret).get_token()
                if closing:
                    result = await update_feishu_message(
                        tenant_access_token=token,
                        message_id=item.message_id,
                        content=json.dumps(
                            card(product, key, item, "已录入或排产已变更")
                        ),
                    )
                    item.closed = result.ok
                else:
                    result = await send_feishu_message(
                        tenant_access_token=token,
                        receive_id_type="chat_id",
                        receive_id=state.config.chat_id,
                        msg_type="interactive",
                        content=json.dumps(
                            card(product, key, item), ensure_ascii=False
                        ),
                        uuid=key,
                    )
                    if result.ok and result.message_id:
                        item.message_id = result.message_id
                        item.attempts = 0
                if not result.ok or not item.message_id:
                    logger.warning(
                        "产量群卡片投递失败 product=%s code=%s", product, result.code
                    )
        except Exception as exc:
            logger.warning(
                "产量群卡片调用失败 product=%s error=%s", product, type(exc).__name__
            )


async def process_product(
    db: AsyncSession, product: Product, now: datetime, active: set[str]
) -> None:
    from app.modules.production.ws_client import ensure_yield_listener

    row = await group_row(db, product, lock=True)
    if not row:
        return
    state = GroupState.model_validate_json(row.value)
    if not state.config.chat_id:
        return
    app = state.app
    if not app:
        return
    secret = decrypt_secret(app.encrypted_app_secret)
    active.add(app.app_id)
    if not secret or not await ensure_yield_listener(app.app_id, secret):
        return
    reminders: dict[str, int] = {}
    pending = await pending_batches(db, product, state, now, reminders=reminders)
    await deliver(state, product, app.app_id, secret, now, pending, reminders=reminders)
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
    expired = _error("该卡片已失效或产量已录入，请核对最新记录")
    row = await group_row(db, product, lock=True)
    if not row:
        return expired
    state = GroupState.model_validate_json(row.value)
    trial = key.startswith("trial_")
    if trial:
        if get_settings().APP_ENV != "development":
            return expired
        cached = await redis_client.get(_trial_key(product, state, key))
        item = Delivery.model_validate_json(cached) if cached else None
    else:
        item = state.deliveries.get(key)
    if (
        not item
        or item.closed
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
    pending = (
        await _trial_batches(db, product, state, now)
        if trial
        else await pending_batches(db, product, state, now)
    )
    if pending.get(item.batch) != item.planned_at:
        return expired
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
        return expired
    if actual and actual.dumped_at and actual.dumped_at != dumped_at:
        return _error("已有实际放罐时刻，请在平台核对后录入")
    if actual and actual.inoculated_at and dumped_at < actual.inoculated_at:
        return _error("放罐时间不得早于移种时间")
    item.closed = True
    if trial:
        # 与正式提交共用配置行锁。只更新临时回执，不持久化填报内容。
        if not await redis_client.set(
            _trial_key(product, state, key),
            item.model_dump_json(),
            xx=True,
            keepttl=True,
        ):
            return expired
        return {
            "toast": {"type": "success", "content": "测试提交成功，未写入正式产量"},
            "card": {"type": "raw", "data": card(product, key, item, "测试提交成功")},
        }
    row.value = state.model_dump_json()
    await record_audit_log(
        db,
        action="production.yield_group.submit",
        user_id=user.id,
        resource_type="production.fermentation_batch_actual",
        extra={"product": product, "batch_no": item.batch, "delivery": key},
    )
    receipt = YieldReceipt(yield_kg=float(amount), submitter=user.name)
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
