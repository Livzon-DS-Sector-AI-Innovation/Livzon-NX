"""Non-tank raw material and packaging weigh tickets to inbound ledger cards."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.secrets import decrypt_secret
from app.modules.warehouse.feishu_fields import (
    FIELD_TYPE_DATE,
    FIELD_TYPE_MULTI_SELECT,
    FIELD_TYPE_SINGLE_SELECT,
)
from app.modules.warehouse.liquid_weigh import (
    MAP_PAGE,
    TANK_SPEC,
    _operator_name,
    _send_raw_cards,
    apply_manual_values,
    cell_text,
    get_settings_row,
    manual_field_name,
    match_bitable_option,
    notify_targets,
    parse_scale_time,
    target_key,
    tons_to_kg,
)
from app.modules.warehouse.models import LiquidWeighNotifySettings, SolidInboundTicket
from app.modules.warehouse.service import WarehouseService

logger = logging.getLogger(__name__)

CHINA = ZoneInfo("Asia/Shanghai")
CARD_MODULE = "warehouse_solid_inbound"
PAGE_KEY = "inbound-ledger"
EDIT_FIELDS = (
    "入库日期",
    "物料类别",
    "物料名称",
    "使用产品",
    "规格",
    "厂内代码",
    "厂内批号",
    "厂家批号",
    "供应商",
    "生产商",
    "计量单位",
    "入库数量",
    "库区",
    "备注",
    "生产日期",
    "有效期",
    "复验期",
    "是否请检",
)
DATE_FIELDS = {"入库日期", "生产日期", "有效期", "复验期"}
NUMBER_FIELDS = {"入库数量"}
PERSON_FIELD = "入库人"
MATCH_FIELDS = {"规格", "厂内代码", "供应商", "生产商"}
FULL_OPTION_FIELDS = {"物料类别", "使用产品", "计量单位", "库区", "是否请检"}
INPUT_MATCH_FIELDS = {"物料名称"}
REFRESH_FIELDS = {"物料名称", "规格", "厂内代码"}
MANUAL_FIELDS = ("供应商", "生产商")
OPEN_MATCH_FIELDS = {"供应商", "生产商", "物料名称"}
BATCH_RE = re.compile(r"^(?P<ym>\d{4})(?P<seq>\d{3})")
CARD_JSON_LIMIT = 28_000
CARD_ELEMENT_LIMIT = 195


def _plain(content: str) -> dict[str, str]:
    return {"tag": "plain_text", "content": content}


def _count_tags(node: object) -> int:
    if isinstance(node, dict):
        return (1 if "tag" in node else 0) + sum(
            _count_tags(value) for value in node.values()
        )
    if isinstance(node, list):
        return sum(_count_tags(item) for item in node)
    return 0


def _option_items(options: list[str]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for option in options:
        text = option.strip()
        if not text or text in seen:
            continue
        seen.add(text)
        items.append({"text": _plain(text), "value": text})
    return items


def batch_serial(batch_no: str, year_month: str) -> int | None:
    matched = BATCH_RE.match(batch_no.strip())
    if not matched or matched.group("ym") != year_month:
        return None
    return int(matched.group("seq"))


def format_batch(year_month: str, serial: int) -> str:
    return f"{year_month}{serial:03d}"


def next_serial(existing: list[int]) -> int:
    return (max(existing) if existing else 0) + 1


def _spec_matches(left: str, right: str) -> bool:
    if not left.strip() or not right.strip():
        return False

    def clean(value: str) -> str:
        return value.strip().replace("（", "(").replace("）", ")").replace(" ", "")

    return clean(left) == clean(right)


def candidate_map_rows(
    material_name: str, map_rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    wanted = material_name.strip()
    exact = [row for row in map_rows if cell_text(row.get("名称")) == wanted]
    if exact:
        return exact
    names: list[str] = []
    for row in map_rows:
        name = cell_text(row.get("名称"))
        if name and (name.startswith(wanted) or wanted.startswith(name)):
            if name not in names:
                names.append(name)
    if len(names) != 1:
        return []
    return [row for row in map_rows if cell_text(row.get("名称")) == names[0]]


def resolve_map_row(
    material_name: str,
    map_rows: list[dict[str, Any]],
    spec: str = "",
) -> dict[str, Any]:
    rows = candidate_map_rows(material_name, map_rows)
    if spec:
        matched = [
            row for row in rows if _spec_matches(cell_text(row.get("规格")), spec)
        ]
        if matched:
            rows = matched
    if not rows:
        return {}
    if len(rows) == 1:
        return rows[0]
    merged: dict[str, Any] = {"名称": cell_text(rows[0].get("名称"))}
    for field in ("物料类别", "使用产品/类别", "厂内代码", "规格", "ERP物料编号"):
        values: list[str] = []
        for row in rows:
            value = cell_text(row.get(field))
            if value and value not in values:
                values.append(value)
        merged[field] = values[0] if len(values) == 1 else ""
    return merged


def resolve_material_code(
    material_name: str,
    *,
    map_rows: list[dict[str, Any]],
    ledger_rows: list[dict[str, Any]],
    spec: str = "",
) -> str:
    mapped = cell_text(resolve_map_row(material_name, map_rows, spec).get("厂内代码"))
    if mapped and mapped != "-":
        return mapped
    for row in reversed(ledger_rows):
        if cell_text(row.get("物料名称")) != material_name:
            continue
        code = cell_text(row.get("厂内代码"))
        if code and code != "-":
            return code
    return ""


def history_serials(
    ledger_rows: list[dict[str, Any]],
    *,
    material_code: str,
    material_name: str,
    year_month: str,
) -> list[int]:
    serials: list[int] = []
    for row in ledger_rows:
        code = cell_text(row.get("厂内代码"))
        name = cell_text(row.get("物料名称"))
        if material_code:
            if code != material_code:
                continue
        elif name != material_name:
            continue
        serial = batch_serial(cell_text(row.get("厂内批号")), year_month)
        if serial is not None:
            serials.append(serial)
    return serials


def build_draft(
    ticket: dict[str, Any],
    *,
    batch_no: str,
    map_row: dict[str, Any],
    material_code: str,
) -> dict[str, str]:
    when = parse_scale_time(ticket.get("SaveTime")) or parse_scale_time(
        ticket.get("TareTime")
    )
    material = cell_text(ticket.get("MaterialName"))
    spec = cell_text(map_row.get("规格")) or cell_text(ticket.get("Specification"))
    supplier = cell_text(ticket.get("CustomerName") or ticket.get("FromUnitName"))
    return {
        "入库日期": when.strftime("%Y-%m-%d") if when else "",
        "物料类别": cell_text(map_row.get("物料类别")),
        "物料名称": cell_text(map_row.get("名称")) or material,
        "使用产品": cell_text(map_row.get("使用产品/类别")),
        "规格": spec,
        "厂内代码": material_code or cell_text(map_row.get("厂内代码")),
        "厂内批号": batch_no,
        "厂家批号": "",
        "供应商": supplier,
        "生产商": "",
        "计量单位": "kg",
        "入库数量": tons_to_kg(ticket.get("Net")),
        "库区": "",
        "备注": "",
        "生产日期": "",
        "有效期": "",
        "复验期": "",
        "是否请检": "",
    }


def field_kind(name: str, schema: dict[str, dict[str, Any]] | None) -> str:
    raw_type = ((schema or {}).get(name) or {}).get("type")
    try:
        field_type = int(raw_type) if raw_type is not None else None
    except (TypeError, ValueError):
        field_type = None
    if field_type == FIELD_TYPE_DATE or (field_type is None and name in DATE_FIELDS):
        return "date"
    if field_type == FIELD_TYPE_SINGLE_SELECT:
        return "select"
    if field_type == FIELD_TYPE_MULTI_SELECT:
        return "multi"
    return "input"


def _field_row(name: str, control: dict[str, Any]) -> dict[str, Any]:
    return {
        "tag": "column_set",
        "flex_mode": "none",
        "horizontal_spacing": "4px",
        "margin": "0px",
        "columns": [
            {
                "tag": "column",
                "width": "auto",
                "vertical_align": "center",
                "elements": [{"tag": "markdown", "content": name}],
            },
            {
                "tag": "column",
                "width": "weighted",
                "weight": 1,
                "vertical_align": "center",
                "elements": [control],
            },
        ],
    }


def _field_control(
    name: str,
    value: str,
    options: list[str],
    *,
    kind: str,
    use_select: bool,
) -> dict[str, Any]:
    callback = {
        "type": "callback",
        "value": {"kind": "solid_inbound_field", "field": name},
    }
    if kind == "date":
        control: dict[str, Any] = {
            "tag": "date_picker",
            "name": name,
            "width": "fill",
            "required": False,
            "placeholder": _plain("请选择日期"),
        }
        parsed = parse_scale_time(value)
        if parsed is not None:
            control["initial_date"] = parsed.strftime("%Y-%m-%d")
        return control
    if use_select and kind == "select":
        merged = list(options)
        if value and value not in merged:
            merged.append(value)
        control = {
            "tag": "select_static",
            "name": name,
            "width": "fill",
            "required": False,
            "placeholder": _plain("请选择或输入筛选"),
            "options": _option_items(merged),
        }
        if name in REFRESH_FIELDS:
            control["behaviors"] = [callback]
        if value:
            control["initial_option"] = value
        return control
    control = {
        "tag": "input",
        "name": name,
        "default_value": value,
        "width": "fill",
        "required": False,
        "placeholder": _plain(
            "输入后自动匹配" if name in INPUT_MATCH_FIELDS else "请输入"
        ),
    }
    if name in REFRESH_FIELDS:
        control["behaviors"] = [callback]
    return control


def _manual_input_row(name: str) -> dict[str, Any]:
    return _field_row(
        manual_field_name(name),
        {
            "tag": "input",
            "name": manual_field_name(name),
            "default_value": "",
            "width": "fill",
            "required": False,
            "placeholder": _plain("系统没有时在此填写"),
        },
    )


def card_title(ticket: SolidInboundTicket, *, submitted: bool) -> str:
    material = (ticket.material_name or "").strip() or "物料"
    if submitted:
        return f"{material}入库已提交"
    return f"{material}过磅待入库"


def render_card(
    ticket: SolidInboundTicket,
    *,
    submitted: bool = False,
    field_options: dict[str, list[str]] | None = None,
    field_schema: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    snapshot = ticket.scale_snapshot or {}
    title = card_title(ticket, submitted=submitted)
    summary = (
        f"磅单 {ticket.weight_code}　车号 {snapshot.get('car_number') or '-'}　"
        f"地磅净重 {snapshot.get('net_tons') or '-'} 吨"
    )
    elements: list[dict[str, Any]] = [{"tag": "markdown", "content": summary}]
    if ticket.error_message and not submitted:
        elements.append(
            {"tag": "markdown", "content": f"上次提交失败：{ticket.error_message}"}
        )
    options = {key: list(value) for key, value in (field_options or {}).items()}
    if submitted:
        for name in (*EDIT_FIELDS, PERSON_FIELD):
            elements.append(
                _field_row(
                    name,
                    {
                        "tag": "markdown",
                        "content": str((ticket.draft_fields or {}).get(name) or "-"),
                    },
                )
            )
        return {
            "schema": "2.0",
            "config": {
                "wide_screen_mode": True,
                "update_multi": True,
                "width_mode": "fill",
            },
            "header": {"template": "green", "title": _plain(title)},
            "body": {"elements": elements},
        }
    select_names = [
        name
        for name in EDIT_FIELDS
        if field_kind(name, field_schema) == "select" and options.get(name)
    ]
    enabled_selects = set(select_names)
    while True:
        inputs: list[dict[str, Any]] = []
        for name in EDIT_FIELDS:
            value = str((ticket.draft_fields or {}).get(name) or "")
            kind = (
                "input"
                if name in INPUT_MATCH_FIELDS
                else field_kind(name, field_schema)
            )
            control = _field_control(
                name,
                value,
                list(options.get(name) or []),
                kind=kind,
                use_select=name in enabled_selects and name not in INPUT_MATCH_FIELDS,
            )
            if name in REFRESH_FIELDS:
                control["behaviors"] = [
                    {
                        "type": "callback",
                        "value": {
                            "module": CARD_MODULE,
                            "ticket_id": str(ticket.id),
                            "kind": "solid_inbound_field",
                            "field": name,
                        },
                    }
                ]
            inputs.append(_field_row(name, control))
            if name in MANUAL_FIELDS:
                inputs.append(_manual_input_row(name))
        inputs.append(
            {
                "tag": "button",
                "name": "submit_solid_inbound",
                "text": _plain("提交入库"),
                "type": "primary",
                "width": "fill",
                "form_action_type": "submit",
                "behaviors": [
                    {
                        "type": "callback",
                        "value": {
                            "module": CARD_MODULE,
                            "ticket_id": str(ticket.id),
                        },
                    }
                ],
            }
        )
        card = {
            "schema": "2.0",
            "config": {
                "wide_screen_mode": True,
                "update_multi": True,
                "width_mode": "fill",
            },
            "header": {"template": "blue", "title": _plain(title)},
            "body": {
                "elements": [
                    *elements,
                    {
                        "tag": "form",
                        "name": "solid_inbound_form",
                        "vertical_spacing": "2px",
                        "padding": "0px",
                        "elements": inputs,
                    },
                ]
            },
        }
        encoded = json.dumps(card, ensure_ascii=False)
        if (
            len(encoded.encode("utf-8")) <= CARD_JSON_LIMIT
            and _count_tags(card) <= CARD_ELEMENT_LIMIT
        ):
            return card
        largest = max(
            enabled_selects,
            key=lambda item: len(options.get(item) or []),
            default="",
        )
        if not largest:
            return card
        current = list(options.get(largest) or [])
        if len(current) > 1:
            trimmed = current[: max(1, len(current) // 2)]
            pinned = str((ticket.draft_fields or {}).get(largest) or "").strip()
            if pinned and pinned not in trimmed:
                trimmed = [pinned, *trimmed[:-1]]
            options[largest] = trimmed
            continue
        enabled_selects.remove(largest)


def feishu_fields(values: dict[str, str]) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for name in (*EDIT_FIELDS, PERSON_FIELD):
        raw = (values.get(name) or "").strip()
        if not raw:
            continue
        if name in DATE_FIELDS:
            parsed = parse_scale_time(raw)
            if parsed is None:
                raise AppException(
                    message=f"{name}格式应为 YYYY-MM-DD", status_code=400
                )
            payload[name] = int(parsed.timestamp() * 1000)
        elif name in NUMBER_FIELDS:
            try:
                payload[name] = float(Decimal(raw))
            except InvalidOperation as exc:
                raise AppException(
                    message=f"{name}必须是数字", status_code=400
                ) from exc
        else:
            payload[name] = raw
    return payload


async def _page_rows(service: WarehouseService, page_key: str) -> list[dict[str, Any]]:
    rows = await service._load_page_rows(page_key, force=False)
    return list(rows or [])


async def load_card_options(
    session: AsyncSession, ticket: SolidInboundTicket
) -> tuple[dict[str, dict[str, Any]], dict[str, list[str]]]:
    from app.modules.warehouse.liquid_weigh import load_bitable_fields

    schema = await load_bitable_fields(session, PAGE_KEY)
    service = WarehouseService(session)
    try:
        rows = await _page_rows(service, PAGE_KEY)
    except Exception:
        logger.exception("solid inbound history options unavailable")
        rows = []
    material = (
        str((ticket.draft_fields or {}).get("物料名称") or "").strip()
        or (ticket.material_name or "").strip()
    )
    try:
        map_rows = await _page_rows(service, MAP_PAGE)
    except Exception:
        logger.exception("solid inbound map options unavailable")
        map_rows = []
    matched_rows = [
        row for row in rows if material and cell_text(row.get("物料名称")) == material
    ]
    map_matches = candidate_map_rows(material, map_rows) if material else []
    options: dict[str, list[str]] = {}
    for name in EDIT_FIELDS:
        if name in INPUT_MATCH_FIELDS or field_kind(name, schema) != "select":
            continue
        values: list[str] = []
        catalog = list((schema.get(name) or {}).get("options") or [])
        if name in FULL_OPTION_FIELDS or len(catalog) <= 30:
            source_rows: list[dict[str, Any]] = []
        elif name in MATCH_FIELDS and material:
            catalog = []
            source_rows = matched_rows
        else:
            source_rows = rows
        for item in catalog:
            text = item.strip()
            if text and text not in values:
                values.append(text)
        for row in source_rows:
            text = cell_text(row.get(name))
            if text and text not in values:
                values.append(text)
        if name == "规格":
            for row in map_matches:
                text = cell_text(row.get("规格"))
                if text and text not in values:
                    values.append(text)
        if name == "厂内代码":
            for row in map_matches:
                text = cell_text(row.get("厂内代码"))
                if text and text not in values:
                    values.append(text)
        current = str((ticket.draft_fields or {}).get(name) or "").strip()
        if current and current not in values:
            values = [current, *values]
        if values:
            options[name] = values
    return schema, options


async def _send_cards(
    session: AsyncSession,
    ticket: SolidInboundTicket,
    settings: LiquidWeighNotifySettings,
) -> None:
    service = WarehouseService(session)
    config = await service.get_active_feishu_config()
    if config is None or not config.app_id or not config.encrypted_app_secret:
        raise AppException(message="仓储飞书应用未配置", status_code=400)
    schema, options = await load_card_options(session, ticket)
    card = render_card(ticket, field_options=options, field_schema=schema)
    targets = notify_targets(settings)
    if not targets:
        raise AppException(message="未配置液体过磅通知接收群或接收人", status_code=400)
    already = set(ticket.sent_targets or [])
    pending = [item for item in targets if target_key(item[0], item[1]) not in already]
    sent = await _send_raw_cards(
        app_id=config.app_id,
        app_secret=decrypt_secret(config.encrypted_app_secret),
        content=json.dumps(card, ensure_ascii=False),
        targets=pending,
    )
    ticket.message_ids = [*(ticket.message_ids or []), *sent["message_ids"]]
    ticket.sent_targets = [*(ticket.sent_targets or []), *sent["targets"]]
    if not ticket.sent_targets:
        ticket.status = "failed"
        ticket.error_message = "飞书卡片发送失败"
    await session.flush()


async def pending_serials(
    session: AsyncSession,
    *,
    material_code: str,
    material_name: str,
    year_month: str,
    exclude_id: UUID | None = None,
) -> list[int]:
    stmt = select(SolidInboundTicket.serial).where(
        SolidInboundTicket.is_deleted.is_(False),
        SolidInboundTicket.year_month == year_month,
        SolidInboundTicket.serial.is_not(None),
    )
    if material_code:
        stmt = stmt.where(SolidInboundTicket.material_code == material_code)
    else:
        stmt = stmt.where(
            SolidInboundTicket.material_code == "",
            SolidInboundTicket.material_name == material_name,
        )
    if exclude_id is not None:
        stmt = stmt.where(SolidInboundTicket.id != exclude_id)
    rows = (await session.scalars(stmt)).all()
    return [int(item) for item in rows if item is not None]


async def allocate_batch(
    session: AsyncSession,
    ledger_rows: list[dict[str, Any]],
    *,
    material_code: str,
    material_name: str,
    year_month: str,
    exclude_id: UUID | None = None,
) -> tuple[int, str]:
    serial = next_serial(
        history_serials(
            ledger_rows,
            material_code=material_code,
            material_name=material_name,
            year_month=year_month,
        )
        + await pending_serials(
            session,
            material_code=material_code,
            material_name=material_name,
            year_month=year_month,
            exclude_id=exclude_id,
        )
    )
    return serial, format_batch(year_month, serial)


async def resolve_typed_fields(
    session: AsyncSession,
    ticket: SolidInboundTicket,
    values: dict[str, str],
) -> dict[str, str]:
    from app.modules.warehouse.liquid_weigh import load_bitable_fields

    schema = await load_bitable_fields(session, PAGE_KEY)
    service = WarehouseService(session)
    try:
        ledger_rows = await _page_rows(service, PAGE_KEY)
        map_rows = await _page_rows(service, MAP_PAGE)
    except Exception:
        logger.exception("solid inbound match catalog unavailable")
        ledger_rows = []
        map_rows = []
    resolved = dict(values)
    material = (resolved.get("物料名称") or ticket.material_name or "").strip()
    for name in EDIT_FIELDS:
        if name not in INPUT_MATCH_FIELDS and field_kind(name, schema) != "select":
            continue
        typed = (resolved.get(name) or "").strip()
        if not typed:
            continue
        catalog: list[str] = []
        for item in (schema.get(name) or {}).get("options") or []:
            text = str(item).strip()
            if text and text not in catalog:
                catalog.append(text)
        if name == "物料名称":
            for row in map_rows:
                text = cell_text(row.get("名称"))
                if text and text not in catalog:
                    catalog.append(text)
        elif name in MATCH_FIELDS and material:
            for row in ledger_rows:
                if cell_text(row.get("物料名称")) != material:
                    continue
                text = cell_text(row.get(name))
                if text and text not in catalog:
                    catalog.append(text)
        if not catalog:
            continue
        value, candidates = match_bitable_option(typed, catalog)
        if candidates and not value:
            preview = "、".join(candidates[:5])
            raise AppException(
                message=f"{name}匹配到多项，请写全称：{preview}",
                status_code=400,
            )
        if value:
            resolved[name] = value
        elif name not in OPEN_MATCH_FIELDS:
            resolved[name] = typed
    return resolved


async def refresh_material_fields(
    session: AsyncSession,
    ticket: SolidInboundTicket,
    values: dict[str, str],
) -> dict[str, str]:
    service = WarehouseService(session)
    map_rows = await _page_rows(service, MAP_PAGE)
    ledger_rows = await _page_rows(service, PAGE_KEY)
    refreshed = dict(values)
    new_name = (refreshed.get("物料名称") or ticket.material_name or "").strip()
    spec = (refreshed.get("规格") or "").strip()
    map_row = resolve_map_row(new_name, map_rows, spec)
    table_name = cell_text(map_row.get("名称")) or new_name

    def _plain_code(value: str) -> str:
        text = (value or "").strip()
        return "" if text == "-" else text

    name_changed = table_name != (ticket.material_name or "")
    code_changed = _plain_code(refreshed.get("厂内代码") or "") != _plain_code(
        ticket.material_code or cell_text((ticket.draft_fields or {}).get("厂内代码"))
    )
    if name_changed:
        refreshed["物料名称"] = table_name
        if cell_text(map_row.get("物料类别")):
            refreshed["物料类别"] = cell_text(map_row.get("物料类别"))
        if cell_text(map_row.get("使用产品/类别")):
            refreshed["使用产品"] = cell_text(map_row.get("使用产品/类别"))
        mapped_spec = cell_text(map_row.get("规格"))
        if mapped_spec:
            refreshed["规格"] = mapped_spec
        code = resolve_material_code(
            table_name,
            map_rows=map_rows,
            ledger_rows=ledger_rows,
            spec=refreshed.get("规格") or "",
        )
        refreshed["厂内代码"] = code or cell_text(map_row.get("厂内代码"))
    elif (refreshed.get("规格") or "") != str(
        (ticket.draft_fields or {}).get("规格") or ""
    ):
        code = resolve_material_code(
            table_name,
            map_rows=map_rows,
            ledger_rows=ledger_rows,
            spec=refreshed.get("规格") or "",
        )
        if code:
            refreshed["厂内代码"] = code
    auto_batch = (refreshed.get("厂内批号") or "").strip() in {
        "",
        ticket.batch_no,
    }
    new_code = (refreshed.get("厂内代码") or "").strip()
    if new_code == "-":
        new_code = ""
    if (name_changed or code_changed or new_code != (ticket.material_code or "")) and (
        auto_batch
    ):
        serial, batch_no = await allocate_batch(
            session,
            ledger_rows,
            material_code=new_code,
            material_name=table_name,
            year_month=ticket.year_month,
            exclude_id=ticket.id,
        )
        refreshed["厂内批号"] = batch_no
        ticket.serial = serial
        ticket.batch_no = batch_no
    ticket.material_name = table_name
    ticket.material_code = new_code
    return refreshed


async def ingest_solid_rows(
    session: AsyncSession,
    settings: LiquidWeighNotifySettings,
    rows: list[dict[str, Any]],
) -> int:
    if settings.enabled_at is None:
        return 0
    service = WarehouseService(session)
    map_rows = await _page_rows(service, MAP_PAGE)
    ledger_rows = await _page_rows(service, PAGE_KEY)
    created = 0
    for row in rows:
        if cell_text(row.get("Specification")) == TANK_SPEC:
            continue
        weight_code = cell_text(row.get("Code") or row.get("BizId"))
        material_name = cell_text(row.get("MaterialName"))
        if not weight_code or not material_name:
            continue
        occurred = parse_scale_time(row.get("SaveTime")) or parse_scale_time(
            row.get("TareTime")
        )
        if occurred is None or occurred < settings.enabled_at.astimezone(CHINA):
            continue
        existing = await session.scalar(
            select(SolidInboundTicket).where(
                SolidInboundTicket.weight_code == weight_code,
                SolidInboundTicket.is_deleted.is_(False),
            )
        )
        if existing is not None:
            continue
        map_row = resolve_map_row(
            material_name, map_rows, cell_text(row.get("Specification"))
        )
        table_name = cell_text(map_row.get("名称")) or material_name
        code = resolve_material_code(
            table_name,
            map_rows=map_rows,
            ledger_rows=ledger_rows,
            spec=cell_text(map_row.get("规格")) or cell_text(row.get("Specification")),
        )
        year_month = occurred.strftime("%y%m")
        serial, batch_no = await allocate_batch(
            session,
            ledger_rows,
            material_code=code,
            material_name=table_name,
            year_month=year_month,
        )
        ticket = SolidInboundTicket(
            weight_code=weight_code,
            status="pending",
            material_name=table_name,
            material_code=code,
            batch_no=batch_no,
            year_month=year_month,
            serial=serial,
            draft_fields=build_draft(
                row, batch_no=batch_no, map_row=map_row, material_code=code
            ),
            scale_snapshot={
                "car_number": cell_text(row.get("CarNumber")),
                "net_tons": cell_text(row.get("Net")),
                "material_name": material_name,
                "save_time": cell_text(row.get("SaveTime")),
            },
        )
        session.add(ticket)
        await session.flush()
        await _send_cards(session, ticket, settings)
        created += 1
    return created


async def find_record_by_batch(
    client: Any, app_token: str, table_id: str, code: str, batch_no: str
) -> str:
    if not batch_no:
        return ""
    filters = [f'CurrentValue.[厂内批号]="{batch_no}"']
    if code:
        filters.append(f'CurrentValue.[厂内代码]="{code}"')
    data = await client.request(
        "GET",
        f"/bitable/v1/apps/{app_token}/tables/{table_id}/records",
        params={"page_size": 1, "filter": "AND(" + ",".join(filters) + ")"},
    )
    items = (data or {}).get("items") or []
    if not items or not isinstance(items[0], dict):
        return ""
    return str(items[0].get("record_id") or "")


async def create_ledger_record(
    client: Any, app_token: str, table_id: str, fields: dict[str, Any]
) -> str:
    path = f"/bitable/v1/apps/{app_token}/tables/{table_id}/records"
    try:
        data = await client.request("POST", path, json_body={"fields": fields})
    except Exception as exc:
        if "Select" not in str(exc) and "option" not in str(exc).lower():
            raise
        from app.modules.warehouse.liquid_weigh import ensure_select_option

        for name, value in fields.items():
            if isinstance(value, str) and value:
                await ensure_select_option(client, app_token, table_id, name, value)
        data = await client.request("POST", path, json_body={"fields": fields})
    record = data.get("record") if isinstance(data, dict) else None
    record_id = str(record.get("record_id") or "") if isinstance(record, dict) else ""
    if not record_id:
        raise AppException(message="写入入库总账失败，请稍后重试", status_code=502)
    return record_id


async def submit_ticket(
    session: AsyncSession,
    ticket_id: UUID,
    values: dict[str, str],
    *,
    operator_open_id: str,
    operator_name: str,
) -> SolidInboundTicket:
    ticket = await session.scalar(
        select(SolidInboundTicket)
        .where(
            SolidInboundTicket.id == ticket_id,
            SolidInboundTicket.is_deleted.is_(False),
        )
        .with_for_update()
    )
    if ticket is None:
        raise AppException(message="入库卡片不存在", status_code=404)
    if ticket.status == "submitted":
        return ticket
    if not operator_name:
        raise AppException(message="无法识别提交人，请稍后重试", status_code=400)
    cleaned = {
        key: cell_text(values.get(key))
        for key in (*EDIT_FIELDS, *(manual_field_name(name) for name in MANUAL_FIELDS))
    }
    apply_manual_values(PAGE_KEY, cleaned)
    cleaned = {key: cleaned.get(key, "") for key in EDIT_FIELDS}
    cleaned = await resolve_typed_fields(session, ticket, cleaned)
    cleaned = await refresh_material_fields(session, ticket, cleaned)
    cleaned[PERSON_FIELD] = operator_name
    fields = feishu_fields(cleaned)
    service = WarehouseService(session)
    config = await service.repo.get_page_feishu_config(PAGE_KEY)
    if not config:
        raise AppException(message="入库总账尚未绑定", status_code=400)
    client = await service._get_material_client(config["app_token"])
    if not ticket.feishu_record_id:
        code = cleaned.get("厂内代码") or ticket.material_code
        batch_no = cleaned.get("厂内批号") or ticket.batch_no
        existing_id = await find_record_by_batch(
            client,
            config["app_token"],
            config["table_id"],
            code,
            batch_no,
        )
        if existing_id and existing_id != (ticket.feishu_record_id or ""):
            ledger_rows = await _page_rows(service, PAGE_KEY)
            serial, batch_no = await allocate_batch(
                session,
                ledger_rows,
                material_code="" if code == "-" else code,
                material_name=cleaned.get("物料名称") or ticket.material_name,
                year_month=ticket.year_month,
                exclude_id=ticket.id,
            )
            taken = (
                batch_serial(
                    cleaned.get("厂内批号") or ticket.batch_no, ticket.year_month
                )
                or 0
            )
            if serial <= taken:
                serial = taken + 1
                batch_no = format_batch(ticket.year_month, serial)
            cleaned["厂内批号"] = batch_no
            ticket.serial = serial
            ticket.batch_no = batch_no
            fields = feishu_fields(cleaned)
            existing_id = ""
        ticket.feishu_record_id = existing_id or await create_ledger_record(
            client, config["app_token"], config["table_id"], fields
        )
        ticket.batch_no = cleaned.get("厂内批号") or ticket.batch_no
    ticket.draft_fields = cleaned
    ticket.status = "submitted"
    ticket.submitted_by_open_id = operator_open_id
    ticket.error_message = None
    await session.commit()
    await _patch_cards(session, ticket)
    return ticket


async def _patch_cards(session: AsyncSession, ticket: SolidInboundTicket) -> None:
    from app.platform.integrations.feishu.auth import (
        FeishuAuth,
        open_feishu_client,
    )

    service = WarehouseService(session)
    config = await service.get_active_feishu_config()
    if config is None or not config.encrypted_app_secret:
        return
    token = await FeishuAuth.get_tenant_access_token(
        config.app_id, decrypt_secret(config.encrypted_app_secret)
    )
    card = render_card(ticket, submitted=True)
    updated = True
    async with open_feishu_client(timeout=20) as client:
        for message_id in ticket.message_ids or []:
            response = await client.patch(
                f"https://open.feishu.cn/open-apis/im/v1/messages/{message_id}",
                headers={"Authorization": f"Bearer {token}"},
                json={"content": json.dumps(card, ensure_ascii=False)},
            )
            body = response.json()
            if body.get("code") != 0:
                updated = False
                logger.error(
                    "solid inbound card patch failed message=%s code=%s",
                    message_id,
                    body.get("code"),
                )
    ticket.cards_updated = updated and bool(ticket.message_ids)
    if not ticket.cards_updated:
        ticket.error_message = "入库已写入，卡片更新失败，系统会重试"
    await session.commit()


async def handle_solid_inbound_card_action(
    envelope: dict[str, Any],
) -> dict[str, Any] | None:
    raw_event = envelope.get("event")
    event: dict[str, Any] = raw_event if isinstance(raw_event, dict) else envelope
    action = event.get("action")
    if not isinstance(action, dict):
        return None
    value = action.get("value")
    if not isinstance(value, dict) or value.get("module") != CARD_MODULE:
        return None
    try:
        parsed_id = UUID(str(value.get("ticket_id")))
    except ValueError:
        return {"toast": {"type": "error", "content": "卡片参数无效"}}
    if value.get("kind") == "solid_inbound_field":
        return await refresh_solid_card(parsed_id, action)
    form_value = action.get("form_value")
    form: dict[str, Any] = form_value if isinstance(form_value, dict) else {}
    operator_value = event.get("operator")
    operator: dict[str, Any] = (
        operator_value if isinstance(operator_value, dict) else {}
    )
    open_id = str(operator.get("open_id") or "")
    from app.core.database import async_session_factory

    async with async_session_factory() as session:
        ticket = await session.scalar(
            select(SolidInboundTicket)
            .where(
                SolidInboundTicket.id == parsed_id,
                SolidInboundTicket.is_deleted.is_(False),
            )
            .with_for_update()
        )
        if ticket is None:
            return {"toast": {"type": "error", "content": "未找到对应入库单"}}
        if ticket.status == "submitted":
            return {
                "toast": {"type": "info", "content": "这张入库单已经提交"},
                "card": {"type": "raw", "data": render_card(ticket, submitted=True)},
            }
        if ticket.status == "submitting":
            return {"toast": {"type": "info", "content": "正在写入入库总账，请稍候"}}
        cleaned = {}
        for key, val in form.items():
            text = cell_text(val)
            if str(key) in DATE_FIELDS:
                parsed = parse_scale_time(text)
                text = parsed.strftime("%Y-%m-%d") if parsed else text
            cleaned[str(key)] = text
        apply_manual_values(PAGE_KEY, cleaned)
        try:
            cleaned = await resolve_typed_fields(session, ticket, cleaned)
            cleaned = await refresh_material_fields(session, ticket, cleaned)
            feishu_fields(cleaned)
        except AppException as exc:
            return {"toast": {"type": "error", "content": exc.message}}
        ticket.draft_fields = {key: cleaned.get(key, "") for key in EDIT_FIELDS}
        ticket.status = "submitting"
        ticket.submitted_by_open_id = open_id
        ticket.error_message = None
        await session.commit()
    asyncio.get_running_loop().create_task(finish_submit(parsed_id))
    return {"toast": {"type": "info", "content": "已收到，正在写入入库总账"}}


def _action_form(action: dict[str, Any]) -> dict[str, str]:
    form_value = action.get("form_value")
    form: dict[str, Any] = form_value if isinstance(form_value, dict) else {}
    cleaned: dict[str, str] = {}
    for key, val in form.items():
        text = cell_text(val)
        if str(key) in DATE_FIELDS:
            parsed = parse_scale_time(text)
            text = parsed.strftime("%Y-%m-%d") if parsed else text
        cleaned[str(key)] = text
    option = cell_text(action.get("option"))
    field = ""
    value = action.get("value")
    if isinstance(value, dict):
        field = str(value.get("field") or "")
    if field and option and not cleaned.get(field):
        cleaned[field] = option
    input_value = cell_text(action.get("input_value"))
    if field and input_value and not cleaned.get(field):
        cleaned[field] = input_value
    return cleaned


async def refresh_solid_card(ticket_id: UUID, action: dict[str, Any]) -> dict[str, Any]:
    from app.core.database import async_session_factory

    async with async_session_factory() as session:
        ticket = await session.scalar(
            select(SolidInboundTicket)
            .where(
                SolidInboundTicket.id == ticket_id,
                SolidInboundTicket.is_deleted.is_(False),
            )
            .with_for_update()
        )
        if ticket is None:
            return {"toast": {"type": "error", "content": "未找到对应入库单"}}
        if ticket.status == "submitted":
            return {
                "toast": {"type": "info", "content": "这张入库单已经提交"},
                "card": {"type": "raw", "data": render_card(ticket, submitted=True)},
            }
        cleaned = {
            key: str((ticket.draft_fields or {}).get(key) or "") for key in EDIT_FIELDS
        }
        cleaned.update(_action_form(action))
        apply_manual_values(PAGE_KEY, cleaned)
        try:
            cleaned = await resolve_typed_fields(session, ticket, cleaned)
            cleaned = await refresh_material_fields(session, ticket, cleaned)
        except AppException as exc:
            return {"toast": {"type": "error", "content": exc.message}}
        ticket.draft_fields = {key: cleaned.get(key, "") for key in EDIT_FIELDS}
        await session.commit()
        schema, options = await load_card_options(session, ticket)
        return {
            "toast": {"type": "info", "content": "已按物料更新"},
            "card": {
                "type": "raw",
                "data": render_card(ticket, field_options=options, field_schema=schema),
            },
        }


async def finish_submit(ticket_id: UUID) -> None:
    from app.core.database import async_session_factory

    async with async_session_factory() as session:
        ticket = await session.scalar(
            select(SolidInboundTicket)
            .where(
                SolidInboundTicket.id == ticket_id,
                SolidInboundTicket.is_deleted.is_(False),
            )
            .with_for_update()
        )
        if ticket is None or ticket.status != "submitting":
            return
        open_id = ticket.submitted_by_open_id or ""
        try:
            await submit_ticket(
                session,
                ticket_id,
                {
                    str(key): cell_text(value)
                    for key, value in (ticket.draft_fields or {}).items()
                },
                operator_open_id=open_id,
                operator_name=await _operator_name(session, open_id),
            )
            await session.commit()
        except Exception as exc:
            await session.rollback()
            logger.exception("solid inbound card submit failed")
            async with async_session_factory() as retry:
                failed = await retry.get(SolidInboundTicket, ticket_id)
                if failed is None:
                    return
                if failed.feishu_record_id:
                    failed.status = "submitted"
                    failed.cards_updated = False
                    failed.error_message = "入库已写入，卡片更新失败，系统会重试"
                elif failed.status == "submitting":
                    failed.status = "pending"
                    failed.error_message = (
                        exc.message
                        if isinstance(exc, AppException)
                        else "写入入库总账失败，请稍后重试"
                    )
                await retry.commit()


async def retry_pending_cards(session: AsyncSession) -> None:
    submitting = (
        await session.scalars(
            select(SolidInboundTicket.id).where(
                SolidInboundTicket.is_deleted.is_(False),
                SolidInboundTicket.status == "submitting",
            )
        )
    ).all()
    for ticket_id in submitting:
        asyncio.get_running_loop().create_task(finish_submit(ticket_id))
    settings = await get_settings_row(session)
    tickets = (
        await session.scalars(
            select(SolidInboundTicket).where(
                SolidInboundTicket.is_deleted.is_(False),
                SolidInboundTicket.status.in_(("pending", "failed", "submitted")),
            )
        )
    ).all()
    for ticket in tickets:
        if ticket.status == "submitted" and not ticket.cards_updated:
            await _patch_cards(session, ticket)
            continue
        if ticket.status == "submitted":
            continue
        missing = [
            target_key(kind, receive_id)
            for kind, receive_id in notify_targets(settings)
            if target_key(kind, receive_id) not in set(ticket.sent_targets or [])
        ]
        if missing or not ticket.message_ids:
            await _send_cards(session, ticket, settings)
