"""Build and process Feishu cards using the native original-sheet ledger."""

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import urlencode
from uuid import UUID, uuid4, uuid5

import httpx
from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import async_session_factory
from app.core.exceptions import AppException
from app.modules.energy.entry_card_schedule import (
    ENTRY_CARD_KIND,
    INVALID_RECIPIENT,
    EntryCardField,
    EntryCardRun,
    entry_actor,
)
from app.modules.energy.entry_card_signals import EntryCardStage, wake_entry_card_stage
from app.modules.energy.entry_card_sources import entry_card_source
from app.modules.energy.ledger_entry import read_entries, source_fields, write_entries
from app.modules.energy.ledger_fields import workbook_field_label
from app.modules.energy.ledger_models import EnergyNotificationRun
from app.modules.energy.ledger_notifications import bot_config
from app.modules.energy.ledger_schemas import (
    BotDefinition,
    DirectReadingItem,
    DirectReadingValue,
    DirectReadingWrite,
)
from app.modules.energy.ledger_service import EnergyLedgerService
from app.modules.energy.ledger_source_policy import SOURCE_CATEGORIES
from app.modules.energy.ledger_workbook import EnergyWorkbookService
from app.platform.identity.public_api import active_user_with_page_permission
from app.platform.integrations.feishu.im import update_feishu_message

logger = logging.getLogger(__name__)
MAX_CARD_COMPONENTS = 200
# Preserve room for the message envelope around the escaped card content.
MAX_ESCAPED_CARD_BYTES = 29_000
CARD_REVISION = 2
SUBMIT_BUTTON_NAME = "submit_energy_readings"
READING_NUMBER = re.compile(r"[0-9]+(?:\.[0-9]*)?|\.[0-9]+")
MAX_READING_LENGTH = 32
INLINE_FIELD_LIMIT = 3


def _plain(content: str) -> dict[str, str]:
    return {"tag": "plain_text", "content": content}


def _link_button(link: tuple[str, str]) -> dict[str, Any]:
    text, url = link
    return {
        "tag": "button",
        "text": _plain(text),
        "behaviors": [{"type": "open_url", "default_url": url}],
    }


def render_energy_card(
    title: str,
    description: str,
    *,
    form: dict[str, Any] | None = None,
    link: tuple[str, str] | None = None,
    subtitle: str | None = None,
    template: str = "blue",
    summary: str | None = None,
    receipt_lines: list[str] | None = None,
) -> str:
    header = {"title": _plain(title), "template": template}
    config: dict[str, object] = {"enable_forward": False, "update_multi": True}
    if summary:
        config["summary"] = {"content": summary}
    if subtitle is not None:
        header["subtitle"] = _plain(subtitle)
    if receipt_lines and len(receipt_lines) <= INLINE_FIELD_LIMIT:
        description = "\n".join([description, *receipt_lines])
    elements = [
        {"tag": "markdown", "content": description}
        if form
        else {"tag": "div", "text": _plain(description)},
        *([form] if form else []),
    ]
    if receipt_lines and len(receipt_lines) > INLINE_FIELD_LIMIT:
        elements.append(
            _folded_panel(
                f"查看提交明细 · {len(receipt_lines)} 项",
                [{"tag": "div", "text": _plain("\n".join(receipt_lines))}],
            )
        )
    if link is not None:
        elements.append(_link_button(link))
    return json.dumps(
        {
            "schema": "2.0",
            "config": config,
            "header": header,
            "body": {"elements": elements},
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )


def energy_report_link(
    bot: BotDefinition,
    dataset: str,
    reading_date: date,
    *,
    open_entry: bool,
) -> tuple[str, str] | None:
    if not bot.base_url:
        return None
    params: dict[str, str | int] = {
        "dataset": dataset,
        "year": reading_date.year,
        "month": reading_date.month,
    }
    if open_entry:
        params["reading_date"] = reading_date.isoformat()
    url = f"{bot.base_url.rstrip('/')}/energy/reports?{urlencode(params)}"
    return "打开能源报表", url


def _card_name(data: EntryCardRun) -> str:
    if data.part_number is not None and data.part_count is not None:
        return f"{data.dataset}（第 {data.part_number}/{data.part_count} 张）"
    return data.dataset


def _card(
    data: EntryCardRun,
    bot: BotDefinition,
    description: str,
    form: dict[str, Any] | None = None,
    *,
    state: str = "待填报",
    template: str = "blue",
) -> str:
    title = f"{state} · {_card_name(data)}"
    return render_energy_card(
        title,
        description,
        form=form,
        link=energy_report_link(
            bot, data.dataset, data.reading_date, open_entry=not data.workbook_mode
        ),
        subtitle=f"数据日期：{data.reading_date}",
        template=template,
        summary=f"{state} · {data.reading_date} · {_card_name(data)}",
        receipt_lines=data.receipt_lines,
    )


def _input(name: str, item: DirectReadingItem) -> dict[str, Any]:
    label = workbook_field_label(item.name) or item.name
    precision = f"最多 {item.precision} 位小数" if item.precision else "填写整数"
    placeholder = (
        f"{item.unit} · {precision}"
        if item.unit and item.unit not in {"原表数值单位", "待确认"}
        else precision
    )
    return {
        "tag": "input",
        "name": name,
        "label": _plain(label),
        "label_position": "top",
        "placeholder": _plain(placeholder),
        "width": "fill",
        "max_length": MAX_READING_LENGTH,
        "required": True,
    }


def _folded_panel(title: str, elements: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "tag": "collapsible_panel",
        "expanded": False,
        "header": {
            "title": _plain(title),
            "icon": {"tag": "standard_icon", "token": "down-small-ccm_outlined"},
            "icon_expanded_angle": -180,
        },
        "vertical_spacing": "8px",
        "elements": elements,
    }


def _form_card(
    run_id: UUID,
    data: EntryCardRun,
    bot: BotDefinition,
    inputs: list[dict[str, Any]],
    *,
    field_count: int | None = None,
) -> str:
    count = len(inputs) if field_count is None else field_count
    description = f"**待填字段 · {count} 项**"
    if data.workbook_mode:
        description += "　当日报表数值（非负数）"
    elif data.dataset == "电量":
        description += "　当日用电量（非负数）"
    submit = {
        "tag": "button",
        "name": SUBMIT_BUTTON_NAME,
        "text": _plain(f"提交本卡 {count} 项"),
        "type": "primary",
        "width": "fill",
        "margin": "4px 0 0 0",
        "form_action_type": "submit",
        "behaviors": [
            {
                "type": "callback",
                "value": {
                    "module": ENTRY_CARD_KIND,
                    "card_revision": CARD_REVISION,
                    "run_id": str(run_id),
                    "ref": str(data.callback_ref),
                },
            }
        ],
    }
    controls = [*inputs, submit]
    if count > INLINE_FIELD_LIMIT:
        # Budget for the worst escaped 12-character preview when sizing parts.
        first = inputs[0]["label"]["content"][:12] if inputs else "\x01" * 12
        controls = [_folded_panel(f"点此填写 · {first}等", controls)]
    return _card(
        data,
        bot,
        description,
        {
            "tag": "form",
            "name": "energy_readings",
            "vertical_spacing": "8px",
            "elements": controls,
        },
    )


def _escaped_size(content: str) -> int:
    return len(json.dumps(content, ensure_ascii=False).encode())


def build_entry_cards(
    run_id: UUID, data: EntryCardRun, bot: BotDefinition, items: list[DirectReadingItem]
) -> list[tuple[UUID, EntryCardRun]]:
    missing = [
        (f"reading_{index}", item)
        for index, item in enumerate(items, start=1)
        if item.value is None and item.draft_value is None
    ]
    if not missing:
        has_draft = any(item.draft_value is not None for item in items)
        description = (
            "已有草稿，请在能源平台继续填写。"
            if has_draft
            else ("你负责的字段已填写。" if data.point_ids else "该表已无待填报字段。")
        )
        return [
            (
                run_id,
                data.model_copy(
                    update={
                        "fields": {},
                        "card_payload": _card(
                            data,
                            bot,
                            description,
                            state="有草稿" if has_draft else "无需填报",
                            template="orange" if has_draft else "grey",
                        ),
                    }
                ),
            )
        ]

    # Use the largest possible page number to budget for the repeated part title.
    preview = (
        data.model_copy(
            update={
                "part_number": len(missing),
                "part_count": len(missing),
            }
        )
        if len(missing) > 1 and data.part_number is None
        else data
    )
    base_size = _escaped_size(
        _form_card(run_id, preview, bot, [], field_count=len(missing))
    )
    # Count tagged labels, placeholders and button text as well as their components.
    fixed_elements = 8 if bot.base_url else 6
    field_limit = (MAX_CARD_COMPONENTS - fixed_elements) // 3
    if field_limit > INLINE_FIELD_LIMIT:
        # The panel, title and icon add three tagged components.
        field_limit -= 1
    parts: list[list[tuple[str, DirectReadingItem]]] = [[]]
    part_size = base_size
    for name, item in missing:
        field_json = json.dumps(
            _input(name, item), ensure_ascii=False, separators=(",", ":")
        )
        # Exclude the two outer string quotes and include the comma before submit.
        field_size = _escaped_size(field_json) - 1
        if base_size + field_size > MAX_ESCAPED_CARD_BYTES:
            raise AppException(422, "单个填报字段超过飞书卡片大小限制")
        if (
            len(parts[-1]) >= field_limit
            or part_size + field_size > MAX_ESCAPED_CARD_BYTES
        ):
            parts.append([])
            part_size = base_size
        parts[-1].append((name, item))
        part_size += field_size

    if data.part_number is not None and len(parts) > 1:
        raise AppException(409, "分卡内容超出新版卡片容量，请重新发送该表的填报卡片")

    cards: list[tuple[UUID, EntryCardRun]] = []
    for number, part in enumerate(parts, start=1):
        part_id = run_id if number == 1 else uuid5(run_id, f"part:{number}")
        card = data.model_copy()
        if len(parts) > 1:
            card.part_number = number
            card.part_count = len(parts)
        card.fields = {
            name: EntryCardField(
                point_id=item.point_id, version=item.version, precision=item.precision
            )
            for name, item in part
        }
        card.card_payload = _form_card(
            part_id, card, bot, [_input(name, item) for name, item in part]
        )
        cards.append((part_id, card))
    return cards


async def prepare_entry_card(
    db: AsyncSession, run: EnergyNotificationRun, bot: BotDefinition
) -> tuple[str, str] | None:
    data = EntryCardRun.model_validate(run.definition)
    actor = await entry_actor(db, data.target)
    if actor is None or not actor.feishu_user_id:
        raise AppException(422, INVALID_RECIPIENT)
    if data.app_id is not None and (
        data.app_id != bot.app_id or actor.feishu_user_id != data.feishu_user_id
    ):
        raise AppException(409, "飞书应用或收件人身份已变更，请重新发送卡片")
    if data.card_payload is not None:
        # Keep the queued form and field versions, but resolve its link at delivery.
        card = json.loads(data.card_payload)
        elements = card["body"]["elements"]
        for index, element in enumerate(elements):
            if element.get("tag") != "button" or not any(
                behavior.get("type") == "open_url"
                for behavior in element.get("behaviors", [])
            ):
                continue
            link = energy_report_link(
                bot, data.dataset, data.reading_date, open_entry=not data.workbook_mode
            )
            if link is None:
                del elements[index]
            else:
                elements[index] = _link_button(link)
            card_payload = json.dumps(card, ensure_ascii=False, separators=(",", ":"))
            if card_payload != data.card_payload:
                data.card_payload = card_payload
                run.definition = data.model_dump(mode="json")
            break
        return actor.feishu_user_id, data.card_payload
    service = EnergyLedgerService(db, actor)
    day = data.reading_date
    edits = await EnergyWorkbookService(service).edits(day.year, day.month)
    meters = (
        await source_fields(service, data.dataset)
        if data.dataset in SOURCE_CATEGORIES
        else []
    )
    source = await entry_card_source(edits, data.dataset, meters, include_cells=True)
    options = source.options
    if data.point_ids is not None:
        selected = set(data.point_ids)
        options = {
            column: field
            for column, field in options.items()
            if field.point_id in selected
        }
        if {field.point_id for field in options.values()} != selected:
            raise AppException(422, "分配的字段已变更，请更新填报计划后重新发送")
    data.workbook_mode = source.workbook_mode
    if data.workbook_mode:
        fields = await edits.card_fields(data.dataset, day, report=source.report) or {}
        items = [item for column, item in fields.values() if column in options]
    else:
        if not options:
            raise AppException(422, f"{data.dataset}尚无可填写的计量字段")
        row = source.report.rows[day.day - 1]
        entries = {
            item.point_id: item
            for item in (await read_entries(service, day, data.dataset)).items
        }
        items = [
            entries[field.point_id].model_copy(
                update={"name": field.name, "unit": field.unit}
            )
            for column, field in options.items()
            if row.cells[str(column)].edit_input is None
        ]
    data.app_id = bot.app_id
    data.recipient_name = actor.name
    data.feishu_user_id = actor.feishu_user_id
    if data.part_number is not None:
        point_ids = {field.point_id for field in data.fields.values()}
        items = [item for item in items if item.point_id in point_ids]
    data.callback_ref = uuid4()
    cards = build_entry_cards(run.id, data, bot, items)
    first = cards[0][1]
    run.definition = first.model_dump(mode="json")
    if len(cards) > 1:
        db.add_all(
            [
                EnergyNotificationRun(
                    id=part_id,
                    task_id=run.task_id,
                    delivery_key=f"entry-card:part:{part_id}",
                    status="pending",
                    attempts=0,
                    definition=part.model_dump(mode="json"),
                    created_at=run.created_at,
                    created_by=run.created_by,
                    updated_by=run.updated_by,
                )
                for part_id, part in cards[1:]
            ]
        )
        # The next send pass can start as soon as all parts are committed.
        await wake_entry_card_stage(db, EntryCardStage.SEND)
        return None
    if first.card_payload is None:
        raise RuntimeError("Prepared entry card is missing its content")
    return actor.feishu_user_id, first.card_payload


def _toast(level: str, content: str) -> dict[str, Any]:
    return {"toast": {"type": level, "content": content}}


def _object(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _card_inputs(data: EntryCardRun) -> dict[str, dict[str, Any]]:
    try:
        elements = json.loads(data.card_payload or "{}")["body"]["elements"]
        form = next(item for item in elements if _object(item).get("tag") == "form")
        controls = form["elements"]
        if controls and _object(controls[0]).get("tag") == "collapsible_panel":
            controls = controls[0]["elements"]
        return {
            item["name"]: item
            for item in controls
            if _object(item).get("tag") == "input" and item.get("name") in data.fields
        }
    except (json.JSONDecodeError, KeyError, TypeError, StopIteration):
        return {}


def submission_lines(data: EntryCardRun) -> list[str]:
    # Keep the sent form's display order and labels even if the workbook changes.
    values = {reading.point_id: reading.value for reading in data.values}
    lines = []
    for name, control in _card_inputs(data).items():
        value = values.get(data.fields[name].point_id)
        label = _object(control.get("label")).get("content")
        if value is None or not isinstance(label, str):
            return []
        hint = _object(control.get("placeholder")).get("content")
        unit = hint.rpartition(" · ")[0] if isinstance(hint, str) else ""
        lines.append(f"{label}：{value:f} {unit}".rstrip())
    return lines if len(lines) == len(data.fields) else []


def _reading_error(data: EntryCardRun, name: str, reason: str) -> AppException:
    field = _card_inputs(data).get(name, {})
    label = _object(field.get("label")).get("content")
    label = label.strip()[:32] if isinstance(label, str) else ""
    title = f"「{label}」" if label else "读数"
    return AppException(422, f"{title}{reason}")


def _submission(data: EntryCardRun, form: object) -> list[DirectReadingValue]:
    submitted = _object(form)
    if submitted.keys() - data.fields.keys():
        raise AppException(422, "填报字段与卡片不匹配，请重新打开卡片后提交")
    values = []
    for name, field in data.fields.items():
        value = submitted.get(name)
        if isinstance(value, str):
            value = value.strip()
        if value is None or value == "":
            raise _reading_error(data, name, "不能为空，请填写后再提交")
        if not isinstance(value, str) or not READING_NUMBER.fullmatch(value):
            raise _reading_error(data, name, "必须填写非负数字，例如 0 或 12.5")
        if len(value) > MAX_READING_LENGTH:
            raise _reading_error(data, name, "超出允许的数值范围或小数位数")
        try:
            reading = DirectReadingValue(
                point_id=field.point_id, value=Decimal(value), version=field.version
            )
        except ValidationError as exc:
            raise _reading_error(data, name, "超出允许的数值范围或小数位数") from exc
        if (
            field.precision is not None
            and len(value.partition(".")[2].rstrip("0")) > field.precision
        ):
            reason = (
                f"最多保留 {field.precision} 位小数"
                if field.precision
                else "请填写整数"
            )
            raise _reading_error(data, name, reason)
        values.append(reading)
    return values


async def _callback_run(
    db: AsyncSession,
    raw_id: object,
    message_id: object,
    app_id: object,
    operator_id: object,
) -> EnergyNotificationRun | None:
    try:
        run_id = UUID(raw_id) if isinstance(raw_id, str) else None
    except ValueError:
        run_id = None
    if run_id is not None:
        run = await db.get(EnergyNotificationRun, run_id)
        if run is not None:
            # Never redirect a known card (including a retired one) to another run.
            if run.is_deleted or run.definition.get("kind") != ENTRY_CARD_KIND:
                return None
            return run

    # Only the original Feishu message may identify a missing callback reference.
    if not all(
        isinstance(key, str) and key.strip()
        for key in (message_id, app_id, operator_id)
    ):
        return None
    matches = (
        await db.scalars(
            select(EnergyNotificationRun)
            .where(
                EnergyNotificationRun.is_deleted.is_(False),
                EnergyNotificationRun.message_id == message_id,
                EnergyNotificationRun.definition["kind"].astext == ENTRY_CARD_KIND,
                EnergyNotificationRun.definition["app_id"].astext == app_id,
                EnergyNotificationRun.definition["feishu_user_id"].astext
                == operator_id,
            )
            .limit(2)
        )
    ).all()
    if len(matches) != 1:
        logger.warning(
            "能源卡片回调未匹配唯一消息 run_id=%s matches=%d",
            run_id,
            len(matches),
        )
        return None
    logger.warning(
        "能源卡片通过原消息恢复回调 run_id=%s reference=%s",
        matches[0].id,
        "unknown" if run_id else "invalid",
    )
    return matches[0]


async def handle_entry_card_action(payload: dict[str, Any]) -> dict[str, Any] | None:
    try:
        async with asyncio.timeout(2.3):
            return await _receive_action(payload)
    except Exception as exc:
        logger.warning("能源卡片收件未确认 error_type=%s", type(exc).__name__)
        return _toast("error", "提交结果未确认，请核对卡片状态。未保存时可在原卡片重试")


async def _receive_action(payload: dict[str, Any]) -> dict[str, Any] | None:
    event = _object(payload.get("event"))
    action = _object(event.get("action"))
    value = _object(action.get("value"))
    if value.get("module") != ENTRY_CARD_KIND:
        return None
    if value.get("card_revision") != CARD_REVISION or payload.get("schema") != "2.0":
        return _toast("error", "这张卡片已停用，请联系管理员重新发送填报卡片")
    message_id = _object(event.get("context")).get("open_message_id")
    app_id = _object(payload.get("header")).get("app_id")
    operator_id = _object(event.get("operator")).get("user_id")
    async with async_session_factory() as db:
        run = await _callback_run(
            db, value.get("run_id"), message_id, app_id, operator_id
        )
        if run is None:
            return _toast(
                "error",
                "未找到对应卡片，本次未提交。请重试，仍失败请联系管理员核对飞书连接",
            )
        data = EntryCardRun.model_validate(run.definition)
        if run.status == "sent" and data.card_payload is None:
            return _toast("error", "这张卡片已停用，请联系管理员重新发送填报卡片")
        recovering = (
            run.status in {"sending", "unknown", "closed"}
            and not run.message_id
            and data.card_payload
            and data.callback_ref
            and value.get("ref") == str(data.callback_ref)
            and value.get("run_id") == str(run.id)
            and isinstance(message_id, str)
            and 0 < len(message_id.strip()) <= 128
        )
        if (
            not data.fields
            or (not recovering and (not run.message_id or message_id != run.message_id))
            or not data.app_id
            or app_id != data.app_id
            or not data.feishu_user_id
            or operator_id != data.feishu_user_id
        ):
            return _toast("error", "仅指定的收件人可以提交这张填报卡片")
        context = f"{data.reading_date} {_card_name(data)} · "
        if run.status == "received":
            return _toast("info", context + "已收到，正在保存")
        if run.status == "completed":
            return _toast("success", context + "已保存")
        if run.status != "sent" and not recovering:
            return _toast("error", context + "未保存，请核对报表或联系管理员重发")
        try:
            data.values = _submission(data, action.get("form_value"))
        except AppException as exc:
            return _toast("error", context + exc.message)
        if recovering and await db.scalar(
            select(EnergyNotificationRun.id)
            .where(EnergyNotificationRun.message_id == message_id)
            .limit(1)
        ):
            return _toast("error", "卡片消息标识冲突，请联系管理员核实")
        accepted = await db.scalar(
            update(EnergyNotificationRun)
            .where(
                EnergyNotificationRun.id == run.id,
                EnergyNotificationRun.is_deleted.is_(False),
                EnergyNotificationRun.message_id == run.message_id,
                EnergyNotificationRun.status == run.status,
            )
            .values(
                definition=data.model_dump(mode="json"),
                status="received",
                message_id=message_id,
                error=None,
                next_attempt_at=None,
            )
            .returning(EnergyNotificationRun.id)
        )
        if accepted is None:
            return _toast("info", context + "填报已处理，请查看卡片结果")
        await wake_entry_card_stage(db, EntryCardStage.SAVE)
        await db.commit()
    return _toast("success", context + "已收到，正在保存")


async def apply_entry_card_submissions(db: AsyncSession, bot: BotDefinition) -> bool:
    batch_size = 5
    runs = await db.scalars(
        select(EnergyNotificationRun)
        .where(
            EnergyNotificationRun.is_deleted.is_(False),
            EnergyNotificationRun.status == "received",
            EnergyNotificationRun.next_attempt_at.is_(None)
            | (EnergyNotificationRun.next_attempt_at <= datetime.now(UTC)),
            EnergyNotificationRun.definition["kind"].astext == ENTRY_CARD_KIND,
        )
        .order_by(EnergyNotificationRun.created_at, EnergyNotificationRun.id)
        .limit(batch_size)
        .with_for_update(skip_locked=True)
    )
    batch = runs.all()
    has_receipts = False
    for run in batch:
        data = EntryCardRun.model_validate(run.definition)
        run.next_attempt_at = None
        try:
            async with db.begin_nested():
                actor = await entry_actor(db, data.target)
                if not bot.enabled or bot.app_id != data.app_id:
                    raise AppException(409, "能源飞书应用配置已变更")
                if actor is None or actor.feishu_user_id != data.feishu_user_id:
                    raise AppException(403, "收件人的账号状态或飞书绑定已变更")
                service = EnergyLedgerService(db, actor)
                await service.repo.serialize_write()
                day = data.reading_date
                edits = await EnergyWorkbookService(service).edits(day.year, day.month)
                if data.workbook_mode:
                    await edits.apply_card(data.dataset, day, data.values)
                else:
                    source = await entry_card_source(
                        edits,
                        data.dataset,
                        await source_fields(service, data.dataset),
                        include_cells=True,
                    )
                    row = source.report.rows[day.day - 1]
                    available = {
                        field.point_id
                        for column, field in source.options.items()
                        if row.cells[str(column)].edit_input is None
                    }
                    if source.workbook_mode or any(
                        value.point_id not in available for value in data.values
                    ):
                        raise AppException(
                            409, "报表填报字段已变更，请重新发送填报卡片"
                        )
                    await write_entries(
                        service,
                        DirectReadingWrite(
                            dataset=data.dataset, reading_date=day, values=data.values
                        ),
                        source="feishu",
                    )
        except AppException as exc:
            run.status, run.error = "submission_failed", exc.message
        except Exception as exc:
            data.save_attempts += 1
            logger.warning(
                "能源填报保存异常 run_id=%s attempt=%d type=%s",
                run.id,
                data.save_attempts,
                type(exc).__name__,
            )
            if data.save_attempts < 3:
                run.next_attempt_at = datetime.now(UTC) + timedelta(
                    seconds=30 * data.save_attempts
                )
                run.error = "保存暂时失败，将自动重试"
                run.definition = data.model_dump(mode="json")
                continue
            run.status, run.error = (
                "submission_failed",
                "保存失败，提交内容已保留，请核实后重试",
            )
        else:
            run.error = None
            run.status = "completed"
            data.saved_at = datetime.now(UTC)
            data.receipt_lines = submission_lines(data)
            data.values = []
            data.card_payload = None
        data.receipt_pending = bot.enabled and bot.app_id == data.app_id
        has_receipts |= data.receipt_pending
        run.definition = data.model_dump(mode="json")
    if has_receipts:
        await wake_entry_card_stage(db, EntryCardStage.RECEIPT)
    return len(batch) == batch_size


async def deliver_entry_card_receipts(
    db: AsyncSession,
    bot: BotDefinition,
    get_token: Callable[[], Awaitable[str]],
    now: datetime,
) -> bool:
    batch_size = 10
    runs = await db.scalars(
        select(EnergyNotificationRun)
        .where(
            EnergyNotificationRun.is_deleted.is_(False),
            EnergyNotificationRun.status.in_(["completed", "submission_failed"]),
            EnergyNotificationRun.definition["receipt_pending"].as_boolean().is_(True),
            (
                EnergyNotificationRun.next_attempt_at.is_(None)
                | (EnergyNotificationRun.next_attempt_at <= now)
            ),
        )
        .order_by(EnergyNotificationRun.created_at, EnergyNotificationRun.id)
        .limit(batch_size)
        .with_for_update(skip_locked=True)
    )
    batch = runs.all()
    for run in batch:
        data = EntryCardRun.model_validate(run.definition)
        data.receipt_pending = False
        if run.message_id and data.app_id == bot.app_id:
            destination = "本月能源报表" if data.workbook_mode else "能源台账"
            source = "能源报表" if data.workbook_mode else "原始数据表"
            saved = run.status == "completed"
            description = f"本卡 {len(data.fields)} 项已保存到{destination}。"
            if not saved:
                instruction = (
                    f"请打开{source}核对并填写。"
                    if bot.base_url
                    else "请联系管理员重新发送填报卡片。"
                )
                description = f"{run.error}。{instruction}"
            data.receipt_attempts += 1
            updated = False
            try:
                result = await update_feishu_message(
                    tenant_access_token=await get_token(),
                    message_id=run.message_id,
                    content=_card(
                        data,
                        bot,
                        description,
                        state="已保存" if saved else "未保存",
                        template="green" if saved else "red",
                    ),
                )
                updated = result.ok
                if updated:
                    data.receipt_lines = []
            except (httpx.HTTPError, RuntimeError, ValueError, AppException):
                logger.info("能源飞书填报结果卡片更新请求失败 run_id=%s", run.id)
            data.receipt_pending = not updated and data.receipt_attempts < 3
            data.receipt_failed = not updated and not data.receipt_pending
            if data.receipt_failed:
                logger.warning("能源飞书填报结果卡片更新失败 run_id=%s", run.id)
        run.definition = data.model_dump(mode="json")
        run.next_attempt_at = (
            now + timedelta(seconds=30) if data.receipt_pending else None
        )
    return len(batch) == batch_size


async def retry_entry_card_receipt(
    service: EnergyLedgerService, record_id: UUID
) -> EnergyNotificationRun:
    run = await service.db.scalar(
        select(EnergyNotificationRun)
        .where(
            EnergyNotificationRun.id == record_id,
            EnergyNotificationRun.is_deleted.is_(False),
            EnergyNotificationRun.definition["kind"].astext == ENTRY_CARD_KIND,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if run is None:
        raise AppException(404, "填报卡片不存在")
    data = EntryCardRun.model_validate(run.definition)
    # Manual receipt retry remains a back-office operation.
    owner = None
    if data.target == service.actor_id:
        owner = await active_user_with_page_permission(
            service.db, data.target, "energy:reports", "operate"
        )
    if (owner is None or not owner.feishu_user_id) and not await service.is_manager():
        raise AppException(404, "填报卡片不存在")
    if (
        run.status != "completed"
        or not run.message_id
        or not data.receipt_failed
        or data.receipt_pending
        or data.receipt_attempts < 3
    ):
        raise AppException(
            409,
            "只有已入账且自动更新失败的填报卡片可手动重试",
            detail={"error_code": "ENERGY_ENTRY_CARD_RECEIPT_NOT_RETRYABLE"},
        )
    config = await bot_config(service.db)
    bot = BotDefinition.model_validate(config.definition) if config else None
    if not bot or not bot.enabled or bot.app_id != data.app_id:
        raise AppException(
            409,
            "原飞书机器人已停用或更换，无法更新原卡片",
            detail={"error_code": "ENERGY_ENTRY_CARD_RECEIPT_BOT_UNAVAILABLE"},
        )

    data.receipt_retries += 1
    service.revision(
        "entry_card_receipt",
        run,
        data.receipt_retries,
        {"previous_attempts": data.receipt_attempts},
        "人工重试更新飞书填报卡片",
    )
    data.receipt_attempts = 0
    data.receipt_pending = True
    data.receipt_failed = False
    run.definition = data.model_dump(mode="json")
    run.next_attempt_at = None
    await service.db.flush()
    await wake_entry_card_stage(service.db, EntryCardStage.RECEIPT)
    return run
