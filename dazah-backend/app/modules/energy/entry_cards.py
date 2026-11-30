"""Build and process Feishu cards using the native original-sheet ledger."""

import json
import logging
from collections.abc import Awaitable, Callable
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlencode
from uuid import UUID

import httpx
from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import async_session_factory
from app.core.exceptions import AppException
from app.modules.energy.entry_card_schedule import (
    ENTRY_CARD_KIND,
    EntryCardField,
    EntryCardRun,
    entry_actor,
)
from app.modules.energy.ledger_entry import read_entries, write_entries
from app.modules.energy.ledger_models import EnergyNotificationRun
from app.modules.energy.ledger_schemas import (
    BotDefinition,
    DirectReadingItem,
    DirectReadingValue,
    DirectReadingWrite,
)
from app.modules.energy.ledger_service import EnergyLedgerService
from app.platform.integrations.feishu.im import update_feishu_message

logger = logging.getLogger(__name__)


def _plain(content: str) -> dict[str, str]:
    return {"tag": "plain_text", "content": content}


def _card(
    data: EntryCardRun,
    bot: BotDefinition,
    description: str,
    form: dict[str, Any] | None = None,
) -> str:
    url = (
        bot.base_url.rstrip("/")
        + "/energy/entry?"
        + urlencode(
            {
                "dataset": data.dataset,
                "date": data.reading_date,
                "source": "feishu-entry-card",
            }
        )
    )
    elements = [
        {"tag": "div", "text": _plain(f"数据日期：{data.reading_date}\n{description}")},
        *([form] if form else []),
        {
            "tag": "button",
            "text": _plain("打开原始数据表"),
            "behaviors": [{"type": "open_url", "default_url": url}],
        },
    ]
    return json.dumps(
        {
            "schema": "2.0",
            "config": {"enable_forward": False, "update_multi": True},
            "header": {"title": _plain(f"{data.dataset}填报"), "template": "blue"},
            "body": {"elements": elements},
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )


def entry_card_content(
    run_id: UUID, data: EntryCardRun, bot: BotDefinition, items: list[DirectReadingItem]
) -> tuple[str, dict[str, EntryCardField]]:
    missing = {
        f"meter_{index}": item
        for index, item in enumerate(items, start=1)
        if item.value is None and item.draft_value is None
    }
    if not missing:
        return _card(data, bot, "请打开原始数据表核对已填报数据或继续填写草稿。"), {}
    fields = [
        {
            "tag": "input",
            "name": name,
            "label": _plain(f"{item.name}（{item.unit}）"),
            "required": True,
        }
        for name, item in missing.items()
    ]
    content = _card(
        data,
        bot,
        "请填写当日电量。" if data.dataset == "电量" else "请填写当日抄录的累计表码。",
        {
            "tag": "form",
            "name": "energy_readings",
            "elements": [
                *fields,
                {
                    "tag": "button",
                    "text": _plain("提交填报"),
                    "type": "primary",
                    "action_type": "form_submit",
                    "form_action_type": "submit",
                    "behaviors": [
                        {
                            "type": "callback",
                            "value": {"module": ENTRY_CARD_KIND, "run_id": str(run_id)},
                        }
                    ],
                },
            ],
        },
    )
    # Four components are used by the description, form, submit button and link.
    # Reserve space for the escaped message envelope within Feishu's 30 KB limit.
    if (
        len(missing) + 4 > 200
        or len(json.dumps(content, ensure_ascii=False).encode()) > 29000
    ):
        return _card(data, bot, "该表字段较多，请打开原始数据表填写。"), {}
    return content, {
        name: EntryCardField(point_id=item.point_id, version=item.version)
        for name, item in missing.items()
    }


async def prepare_entry_card(
    db: AsyncSession, run: EnergyNotificationRun, bot: BotDefinition
) -> tuple[str, str]:
    data = EntryCardRun.model_validate(run.definition)
    actor = await entry_actor(db, data.target)
    if actor is None or not actor.feishu_user_id:
        raise AppException(422, "收件人需绑定飞书用户 ID 并具有原始数据填写权限")
    if data.card_content:
        if data.app_id != bot.app_id or actor.feishu_user_id != data.feishu_user_id:
            raise AppException(409, "飞书应用或收件人身份已变更，请重新发送卡片")
        return actor.feishu_user_id, data.card_content
    readings = await read_entries(
        EnergyLedgerService(db, actor), data.reading_date, data.dataset
    )
    if not readings.items:
        raise AppException(422, f"{data.dataset}尚无可填写的计量字段")
    content, fields = entry_card_content(run.id, data, bot, readings.items)
    data.app_id = bot.app_id
    data.recipient_name = actor.name
    data.feishu_user_id = actor.feishu_user_id
    data.fields = fields
    data.card_content = content
    run.definition = data.model_dump(mode="json")
    return actor.feishu_user_id, content


def _toast(level: str, content: str) -> dict[str, Any]:
    return {"toast": {"type": level, "content": content}}


def _submission(data: EntryCardRun, form: object) -> list[DirectReadingValue]:
    if not isinstance(form, dict) or set(form) != set(data.fields):
        raise ValueError("Unexpected field set")
    values = []
    for name, field in data.fields.items():
        value = form[name]
        if not isinstance(value, str) or not 0 < len(value.strip()) <= 32:
            raise ValueError("Invalid reading")
        values.append(
            DirectReadingValue(
                point_id=field.point_id, value=Decimal(value), version=field.version
            )
        )
    return values


def _object(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


async def handle_entry_card_action(payload: dict[str, Any]) -> dict[str, Any] | None:
    event = _object(payload.get("event"))
    action = _object(event.get("action"))
    value = _object(action.get("value"))
    if value.get("module") != ENTRY_CARD_KIND:
        return None
    try:
        run_id = UUID(value.get("run_id", ""))
    except (AttributeError, TypeError, ValueError):
        return _toast("error", "无法识别这张填报卡片")
    async with async_session_factory() as db:
        run = await db.scalar(
            select(EnergyNotificationRun).where(
                EnergyNotificationRun.id == run_id,
                EnergyNotificationRun.is_deleted.is_(False),
                EnergyNotificationRun.definition["kind"].astext == ENTRY_CARD_KIND,
            )
        )
        if run is None:
            return _toast("error", "无法识别这张填报卡片")
        data = EntryCardRun.model_validate(run.definition)
        if (
            not data.fields
            or not run.message_id
            or _object(event.get("context")).get("open_message_id") != run.message_id
            or _object(payload.get("header")).get("app_id") != data.app_id
            or not data.feishu_user_id
            or _object(event.get("operator")).get("user_id") != data.feishu_user_id
        ):
            return _toast("error", "仅指定的收件人可以提交这张填报卡片")
        if run.status == "received":
            return _toast("info", "已收到填报，正在写入能源台账")
        if run.status == "completed":
            return _toast("success", "本卡片的填报已保存")
        if run.status != "sent":
            return _toast("error", "请打开原始数据表核对并填写")
        try:
            data.values = _submission(data, action.get("form_value"))
        except (InvalidOperation, ValidationError, ValueError):
            return _toast("error", "请填写卡片中的全部字段，读数须为非负数")
        accepted = await db.scalar(
            update(EnergyNotificationRun)
            .where(
                EnergyNotificationRun.id == run_id,
                EnergyNotificationRun.status == "sent",
            )
            .values(definition=data.model_dump(mode="json"), status="received")
            .returning(EnergyNotificationRun.id)
        )
        if accepted is None:
            return _toast("info", "填报已处理，请查看卡片结果")
        await db.commit()
    return _toast("success", "已收到填报，正在写入能源台账")


async def apply_entry_card_submissions(db: AsyncSession, bot: BotDefinition) -> None:
    runs = await db.scalars(
        select(EnergyNotificationRun)
        .where(
            EnergyNotificationRun.status == "received",
            EnergyNotificationRun.definition["kind"].astext == ENTRY_CARD_KIND,
        )
        .order_by(EnergyNotificationRun.created_at, EnergyNotificationRun.id)
        .limit(5)
        .with_for_update(skip_locked=True)
    )
    for run in runs:
        data = EntryCardRun.model_validate(run.definition)
        try:
            async with db.begin_nested():
                actor = await entry_actor(db, data.target)
                if not bot.enabled or bot.app_id != data.app_id:
                    raise AppException(409, "能源飞书应用配置已变更")
                if actor is None or actor.feishu_user_id != data.feishu_user_id:
                    raise AppException(403, "收件人的身份或原始数据填写权限已变更")
                await write_entries(
                    EnergyLedgerService(db, actor),
                    DirectReadingWrite(
                        dataset=data.dataset,
                        reading_date=data.reading_date,
                        values=data.values,
                    ),
                    source="feishu",
                )
        except AppException as exc:
            run.status, run.error = "submission_failed", exc.message
        else:
            run.status = "completed"
        data.values = []
        data.card_content = None
        data.receipt_pending = bot.enabled and bot.app_id == data.app_id
        run.definition = data.model_dump(mode="json")


async def deliver_entry_card_receipts(
    db: AsyncSession, bot: BotDefinition, get_token: Callable[[], Awaitable[str]]
) -> None:
    runs = await db.scalars(
        select(EnergyNotificationRun)
        .where(
            EnergyNotificationRun.status.in_(["completed", "submission_failed"]),
            EnergyNotificationRun.definition["receipt_pending"].as_boolean().is_(True),
        )
        .order_by(EnergyNotificationRun.created_at, EnergyNotificationRun.id)
        .limit(10)
        .with_for_update(skip_locked=True)
    )
    for run in runs:
        data = EntryCardRun.model_validate(run.definition)
        data.receipt_pending = False
        if run.message_id and data.app_id == bot.app_id:
            description = (
                "已保存到能源台账。"
                if run.status == "completed"
                else f"{run.error}。请打开原始数据表核对并填写。"
            )
            data.receipt_attempts += 1
            updated = False
            try:
                result = await update_feishu_message(
                    tenant_access_token=await get_token(),
                    message_id=run.message_id,
                    content=_card(data, bot, description),
                )
                updated = result.ok
            except (httpx.HTTPError, RuntimeError, ValueError, AppException):
                logger.info("能源飞书填报结果卡片更新请求失败 run_id=%s", run.id)
            data.receipt_pending = not updated and data.receipt_attempts < 3
            if not updated and not data.receipt_pending:
                logger.warning("能源飞书填报结果卡片更新失败 run_id=%s", run.id)
        run.definition = data.model_dump(mode="json")
