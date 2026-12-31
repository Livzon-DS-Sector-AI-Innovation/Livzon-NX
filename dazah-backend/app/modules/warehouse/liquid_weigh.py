"""Liquid tanker weigh tickets to warehouse inbound cards."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urljoin
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.secrets import decrypt_secret, encrypt_secret
from app.modules.warehouse.feishu_fields import (
    FIELD_TYPE_DATE,
    FIELD_TYPE_MULTI_SELECT,
    FIELD_TYPE_SINGLE_SELECT,
)
from app.modules.warehouse.models import LiquidWeighNotifySettings, LiquidWeighTicket
from app.modules.warehouse.service import WarehouseService

logger = logging.getLogger(__name__)

CHINA = ZoneInfo("Asia/Shanghai")
CARD_MODULE = "warehouse_liquid_weigh"
SUGAR_PAGE = "liquid-sugar-inbound"
RAW_PAGE = "liquid-raw-inbound"
MAP_PAGE = "material-name-code-map"
SUGAR_NAME = "液糖"
TANK_SPEC = "槽车"
BATCH_RE = re.compile(r"^(?P<code>.+)-(?P<ym>\d{4})(?P<seq>\d{3,})$")

# 地磅物料名与液体入库表选项不完全一致，按现场历史名称对齐。
WEIGH_NAME_ALIASES = {
    "液体聚铁": "液态聚铁",
    "工业浓硫酸": "硫酸",
    "工业丙酮": "丙酮",
    "稀硝酸": "硝酸",
    "玉米浆(MV)": "玉米浆（MV）",
}

SUGAR_EDIT_FIELDS = (
    "月",
    "日",
    "日期",
    "入库批号",
    "厂家批号",
    "经销商",
    "规格",
    "件数",
    "数量kg",
    "备注",
    "是否请检",
    "生产日期",
    "有效期",
)
RAW_EDIT_FIELDS = (
    "入库日期",
    "物料名称",
    "入库批号",
    "规格",
    "厂家批号",
    "供应商",
    "生产商",
    "计量单位",
    "入库数量",
    "备注",
    "生产日期",
    "有效期",
    "是否请检",
)
DATE_FIELDS = {"日期", "入库日期", "生产日期", "有效期"}
NUMBER_FIELDS = {"月", "日", "件数", "数量kg", "入库数量"}
SUGAR_SELECT_FIELDS = {"是否请检"}
RAW_SELECT_FIELDS = {
    "计量单位",
    "是否请检",
}
SUGAR_OPEN_FIELDS = {"经销商", "规格"}
RAW_OPEN_FIELDS = {"物料名称", "规格", "供应商", "生产商"}
RAW_MULTI_FIELDS = {"备注"}
MATERIAL_MATCH_FIELDS = {"规格", "供应商", "生产商"}
INPUT_MATCH_FIELDS = {"物料名称"}
SUGAR_MANUAL_FIELDS = ("经销商",)
RAW_MANUAL_FIELDS = ("供应商", "生产商")
CARD_JSON_LIMIT = 28_000
CARD_ELEMENT_LIMIT = 180


def cell_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return "、".join(part for part in (cell_text(item) for item in value) if part)
    if isinstance(value, dict):
        return str(value.get("text") or value.get("name") or "").strip()
    return str(value).strip()


def normalize_material_name(name: str) -> str:
    cleaned = name.strip().replace("(", "（").replace(")", "）")
    return WEIGH_NAME_ALIASES.get(
        name.strip(), WEIGH_NAME_ALIASES.get(cleaned, cleaned)
    )


def material_matches(left: str, right: str) -> bool:
    if not left.strip() or not right.strip():
        return False
    return left.strip() == right.strip() or normalize_material_name(
        left
    ) == normalize_material_name(right)


def normalize_match_text(value: str) -> str:
    return (
        value.strip()
        .replace("（", "(")
        .replace("）", ")")
        .replace(" ", "")
        .replace("　", "")
    )


def match_bitable_option(typed: str, options: list[str]) -> tuple[str, list[str]]:
    raw = typed.strip()
    if not raw:
        return "", []
    if raw in options:
        return raw, [raw]
    needle = normalize_match_text(raw)
    exact = [item for item in options if normalize_match_text(item) == needle]
    if len(exact) == 1:
        return exact[0], exact
    if len(exact) > 1:
        return "", exact
    contains = [item for item in options if needle in normalize_match_text(item)]
    if len(contains) == 1:
        return contains[0], contains
    if contains:
        return "", contains
    return raw, []


def route_page_key(material_name: str) -> str:
    if (
        normalize_material_name(material_name) == SUGAR_NAME
        or material_name.strip() == SUGAR_NAME
    ):
        return SUGAR_PAGE
    return RAW_PAGE


def tons_to_kg(value: object) -> str:
    try:
        tons = Decimal(str(value).strip())
    except (InvalidOperation, AttributeError):
        return ""
    kg = (tons * Decimal(1000)).quantize(Decimal("0.01"))
    if kg == kg.to_integral():
        return str(int(kg))
    return format(kg.normalize(), "f")


def scale_net_kg(row: dict[str, Any]) -> str:
    kg = tons_to_kg(row.get("Net"))
    if not kg:
        return ""
    try:
        if Decimal(kg) <= 0:
            return ""
    except InvalidOperation:
        return ""
    return kg


def scale_occurred_at(row: dict[str, Any]) -> datetime | None:
    return (
        parse_scale_time(row.get("SaveTime"))
        or parse_scale_time(row.get("TareTime"))
        or parse_scale_time(row.get("GrossTime"))
    )


def weigh_day(row: dict[str, Any]) -> str:
    for key in ("GrossTime", "SaveTime", "TareTime"):
        text = cell_text(row.get(key))
        if len(text) >= 10:
            return text[:10]
    occurred = scale_occurred_at(row)
    if occurred is None:
        return ""
    return occurred.astimezone(CHINA).strftime("%Y-%m-%d")


def dispatch_audited(row: dict[str, Any]) -> bool:
    value = row.get("AuditSign")
    if value is True:
        return True
    return cell_text(value) in {"1", "1.0"}


def _dispatch_time(row: dict[str, Any]) -> datetime | None:
    return (
        parse_scale_time(row.get("SaveTime"))
        or parse_scale_time(row.get("AuditTime"))
        or parse_scale_time(row.get("DispatchDate"))
    )


def match_purchase_dispatch(
    row: dict[str, Any],
    dispatches: list[dict[str, Any]],
    used_codes: set[str],
) -> dict[str, Any] | None:
    car = cell_text(row.get("CarNumber"))
    material = cell_text(row.get("MaterialName"))
    if not car or not material:
        return None
    biz_id = cell_text(row.get("BizId"))
    if biz_id and biz_id not in used_codes:
        for item in dispatches:
            if (
                cell_text(item.get("Code")) == biz_id
                and cell_text(item.get("CarNumber")) == car
                and cell_text(item.get("MaterialName")) == material
            ):
                return item
    day = weigh_day(row)
    candidates = [
        item
        for item in dispatches
        if cell_text(item.get("Code")) not in used_codes
        and cell_text(item.get("CarNumber")) == car
        and cell_text(item.get("MaterialName")) == material
        and (not day or cell_text(item.get("DispatchDate"))[:10] == day)
    ]
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    occurred = parse_scale_time(row.get("GrossTime")) or scale_occurred_at(row)

    def distance(item: dict[str, Any]) -> float:
        stamp = _dispatch_time(item)
        if occurred is None or stamp is None:
            return float("inf")
        return abs((stamp - occurred).total_seconds())

    return min(candidates, key=distance)


def weigh_dispatch_audited(
    row: dict[str, Any],
    dispatches: list[dict[str, Any]],
    used_codes: set[str],
) -> bool:
    matched = match_purchase_dispatch(row, dispatches, used_codes)
    if matched is None:
        return False
    code = cell_text(matched.get("Code"))
    if code:
        used_codes.add(code)
    return dispatch_audited(matched)


def weight_field(page_key: str) -> str:
    return "数量kg" if page_key == SUGAR_PAGE else "入库数量"


def ticket_has_net(ticket: LiquidWeighTicket) -> bool:
    snapshot = ticket.scale_snapshot or {}
    return bool(scale_net_kg({"Net": snapshot.get("net_tons")}))


def parse_scale_time(value: object) -> datetime | None:
    text = cell_text(value)
    if not text:
        return None
    if re.match(r"^\d{4}-\d{2}-\d{2} \+", text):
        text = text[:10]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            sample = text[:19] if fmt.endswith("%S") else text[:10]
            return datetime.strptime(sample, fmt).replace(tzinfo=CHINA)
        except ValueError:
            continue
    return None


def batch_parts(batch_no: str) -> tuple[str, str, int] | None:
    matched = BATCH_RE.match(batch_no.strip())
    if not matched:
        return None
    return matched.group("code"), matched.group("ym"), int(matched.group("seq"))


def format_batch(code: str, year_month: str, serial: int) -> str:
    width = max(3, len(str(serial)))
    return f"{code}-{year_month}{serial:0{width}d}"


def next_serial(existing: list[int]) -> int:
    return (max(existing) if existing else 0) + 1


def resolve_material_code(
    material_name: str,
    *,
    history_batches: list[str],
    map_rows: list[dict[str, Any]],
) -> str:
    prefixes: dict[str, int] = {}
    for batch in history_batches:
        parts = batch_parts(batch)
        if parts:
            prefixes[parts[0]] = prefixes.get(parts[0], 0) + 1
    if prefixes:
        return max(prefixes.items(), key=lambda item: (item[1], item[0]))[0]
    wanted = {material_name, normalize_material_name(material_name)}
    for row in map_rows:
        name = cell_text(row.get("名称"))
        code = cell_text(row.get("厂内代码"))
        if name in wanted and code and code != "-":
            return code
    return ""


def history_serials(batches: list[str], code: str, year_month: str) -> list[int]:
    serials: list[int] = []
    for batch in batches:
        parts = batch_parts(batch)
        if parts and parts[0] == code and parts[1] == year_month:
            serials.append(parts[2])
    return serials


def build_draft(page_key: str, ticket: dict[str, Any], batch_no: str) -> dict[str, str]:
    when = scale_occurred_at(ticket)
    date_text = when.strftime("%Y-%m-%d") if when else ""
    kg = scale_net_kg(ticket)
    spec = cell_text(ticket.get("Specification")) or TANK_SPEC
    supplier = cell_text(ticket.get("CustomerName") or ticket.get("FromUnitName"))
    material = normalize_material_name(cell_text(ticket.get("MaterialName")))
    if page_key == SUGAR_PAGE:
        return {
            "日期": date_text,
            "月": str(when.month) if when else "",
            "日": str(when.day) if when else "",
            "入库批号": batch_no,
            "厂家批号": "",
            "经销商": supplier,
            "规格": spec,
            "件数": "",
            "数量kg": kg,
            "填写人": "",
            "备注": "",
            "是否请检": "",
            "生产日期": "",
            "有效期": "",
        }
    return {
        "入库日期": date_text,
        "物料名称": material,
        "入库批号": batch_no,
        "规格": spec,
        "厂家批号": "",
        "供应商": supplier,
        "生产商": "",
        "计量单位": "kg",
        "入库数量": kg,
        "备注": "",
        "生产日期": "",
        "有效期": "",
        "入库人": "",
        "是否请检": "",
    }


def edit_fields(page_key: str) -> tuple[str, ...]:
    return SUGAR_EDIT_FIELDS if page_key == SUGAR_PAGE else RAW_EDIT_FIELDS


def person_field(page_key: str) -> str:
    return "填写人" if page_key == SUGAR_PAGE else "入库人"


def display_fields(page_key: str) -> tuple[str, ...]:
    return (*edit_fields(page_key), person_field(page_key))


def sync_sugar_month_day(page_key: str, values: dict[str, str]) -> None:
    if page_key != SUGAR_PAGE:
        return
    parsed = parse_scale_time(values.get("日期"))
    if parsed is None:
        return
    values["月"] = str(parsed.month)
    values["日"] = str(parsed.day)


def target_key(receive_type: str, receive_id: str) -> str:
    return f"{receive_type}:{receive_id}"


def notify_targets(settings: LiquidWeighNotifySettings) -> list[tuple[str, str]]:
    return [
        *(("open_id", item) for item in settings.recipient_open_ids or []),
        *(("chat_id", item) for item in settings.recipient_chat_ids or []),
    ]


def select_fields(page_key: str) -> set[str]:
    return SUGAR_SELECT_FIELDS if page_key == SUGAR_PAGE else RAW_SELECT_FIELDS


def open_fields(page_key: str) -> set[str]:
    return SUGAR_OPEN_FIELDS if page_key == SUGAR_PAGE else RAW_OPEN_FIELDS


def multi_fields(page_key: str) -> set[str]:
    return set() if page_key == SUGAR_PAGE else RAW_MULTI_FIELDS


def manual_entry_fields(page_key: str) -> tuple[str, ...]:
    return SUGAR_MANUAL_FIELDS if page_key == SUGAR_PAGE else RAW_MANUAL_FIELDS


def manual_field_name(name: str) -> str:
    return f"{name}手动"


def apply_manual_values(page_key: str, values: dict[str, str]) -> None:
    for name in manual_entry_fields(page_key):
        typed = (values.get(manual_field_name(name)) or "").strip()
        if typed:
            values[name] = typed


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


def field_control_kind(
    page_key: str,
    name: str,
    field_schema: dict[str, dict[str, Any]] | None,
) -> str:
    schema = (field_schema or {}).get(name) or {}
    raw_type = schema.get("type")
    try:
        field_type = int(raw_type) if raw_type is not None else None
    except (TypeError, ValueError):
        field_type = None
    if field_type == FIELD_TYPE_DATE or (field_type is None and name in DATE_FIELDS):
        return "date"
    if field_type == FIELD_TYPE_MULTI_SELECT or (
        field_type is None and name in multi_fields(page_key)
    ):
        return "multi"
    if field_type == FIELD_TYPE_SINGLE_SELECT or (
        field_type is None
        and (name in select_fields(page_key) or name in open_fields(page_key))
    ):
        return "select"
    return "input"


def _field_control(
    page_key: str,
    name: str,
    value: str,
    options: list[str],
    *,
    use_select: bool,
    kind: str = "",
) -> dict[str, Any]:
    control_kind = kind or field_control_kind(page_key, name, None)
    if control_kind == "date":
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
    if use_select and control_kind == "multi":
        selected = [part for part in value.split("、") if part]
        merged = list(options)
        for part in selected:
            if part not in merged:
                merged.append(part)
        return {
            "tag": "multi_select_static",
            "name": name,
            "width": "fill",
            "required": False,
            "placeholder": _plain("请选择或输入筛选"),
            "selected_values": selected,
            "options": _option_items(merged),
        }
    if use_select and control_kind == "select":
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
        if value:
            control["initial_option"] = value
        return control
    placeholder = "输入后自动匹配" if name in INPUT_MATCH_FIELDS else "请输入"
    return {
        "tag": "input",
        "name": name,
        "default_value": value,
        "width": "fill",
        "required": False,
        "placeholder": _plain(placeholder),
    }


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


def card_title(ticket: LiquidWeighTicket, *, submitted: bool) -> str:
    material = (ticket.material_name or "").strip()
    if not material:
        material = str((ticket.draft_fields or {}).get("物料名称") or "").strip()
    if not material and ticket.page_key == SUGAR_PAGE:
        material = SUGAR_NAME
    material = material or "液体"
    if submitted and ticket.status == "awaiting_weight":
        return f"{material}基础信息已提交"
    if submitted:
        return f"{material}入库已提交"
    return f"{material}过磅待入库"


def _field_row(name: str, *controls: dict[str, Any]) -> dict[str, Any]:
    columns: list[dict[str, Any]] = [
        {
            "tag": "column",
            "width": "auto",
            "vertical_align": "center",
            "elements": [{"tag": "markdown", "content": name}],
        }
    ]
    for index, control in enumerate(controls):
        columns.append(
            {
                "tag": "column",
                "width": "weighted",
                "weight": 3 if index == 0 else 2,
                "vertical_align": "center",
                "elements": [control],
            }
        )
    return {
        "tag": "column_set",
        "flex_mode": "none",
        "horizontal_spacing": "4px",
        "margin": "0px",
        "columns": columns,
    }


def render_card(
    ticket: LiquidWeighTicket,
    *,
    submitted: bool = False,
    field_options: dict[str, list[str]] | None = None,
    field_schema: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    snapshot = ticket.scale_snapshot or {}
    locked = submitted or ticket.status == "awaiting_weight"
    title = card_title(ticket, submitted=locked)
    net_tons = str(snapshot.get("net_tons") or "").strip()
    if scale_net_kg({"Net": net_tons}):
        weight_text = f"地磅净重 {net_tons} 吨"
    else:
        weight_text = f"一磅毛重 {snapshot.get('gross_tons') or '-'} 吨，净重待二磅"
    summary = (
        f"磅单 {ticket.weight_code}　车号 {snapshot.get('car_number') or '-'}　"
        f"{weight_text}"
    )
    elements: list[dict[str, Any]] = [
        {"tag": "markdown", "content": summary},
    ]
    if ticket.error_message and not submitted:
        elements.append(
            {"tag": "markdown", "content": f"上次提交失败：{ticket.error_message}"}
        )
    if not submitted and not ticket.batch_no:
        elements.append(
            {
                "tag": "markdown",
                "content": "未匹配到物料代码，入库批号请手工填写，系统不会编造代码。",
            }
        )
    options = {key: list(value) for key, value in (field_options or {}).items()}
    if ticket.status == "awaiting_weight":
        elements.append(
            {
                "tag": "markdown",
                "content": "基础信息已写入入库表，二磅出净重后系统会补录重量。",
            }
        )
        submitted = True
    if submitted:
        for name in display_fields(ticket.page_key):
            elements.append(
                _field_row(
                    name,
                    {
                        "tag": "markdown",
                        "content": str(ticket.draft_fields.get(name) or "-"),
                    },
                )
            )
    else:
        select_names = [
            name
            for name in edit_fields(ticket.page_key)
            if field_control_kind(ticket.page_key, name, field_schema)
            in {"select", "multi"}
        ]
        enabled_selects = {name for name in select_names if options.get(name)}
        inputs: list[dict[str, Any]] = []
        card: dict[str, Any] = {}
        while True:
            inputs = []
            for name in edit_fields(ticket.page_key):
                if name == weight_field(ticket.page_key) and not ticket_has_net(ticket):
                    inputs.append(
                        _field_row(name, {"tag": "markdown", "content": "待二磅"})
                    )
                    continue
                value = str(ticket.draft_fields.get(name) or "")
                kind = field_control_kind(ticket.page_key, name, field_schema)
                option_values = list(options.get(name) or [])
                use_select = name in enabled_selects
                if (
                    ticket.page_key == RAW_PAGE
                    and name in INPUT_MATCH_FIELDS
                    and len(option_values) > 30
                ):
                    kind = "input"
                    use_select = False
                control = _field_control(
                    ticket.page_key,
                    name,
                    value,
                    option_values,
                    use_select=use_select,
                    kind=kind,
                )
                if ticket.page_key == RAW_PAGE and name == "物料名称":
                    control["behaviors"] = [
                        {
                            "type": "callback",
                            "value": {
                                "module": CARD_MODULE,
                                "ticket_id": str(ticket.id),
                                "kind": "liquid_weigh_field",
                                "field": name,
                            },
                        }
                    ]
                inputs.append(_field_row(name, control))
                if name in manual_entry_fields(ticket.page_key):
                    inputs.append(_manual_input_row(name))
            inputs.append(
                {
                    "tag": "button",
                    "name": "submit_liquid_weigh",
                    "text": _plain(
                        "提交入库" if ticket_has_net(ticket) else "提交基础信息"
                    ),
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
                "header": {
                    "template": "blue",
                    "title": _plain(title),
                },
                "body": {
                    "elements": [
                        *elements,
                        {
                            "tag": "form",
                            "name": "liquid_weigh_form",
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
                pinned = str(ticket.draft_fields.get(largest) or "").strip()
                if pinned and pinned not in trimmed:
                    trimmed = [pinned, *trimmed[:-1]]
                options[largest] = trimmed
                continue
            enabled_selects.remove(largest)
    return {
        "schema": "2.0",
        "config": {
            "wide_screen_mode": True,
            "update_multi": True,
            "width_mode": "fill",
        },
        "header": {
            "template": "green",
            "title": _plain(title),
        },
        "body": {"elements": elements},
    }


def feishu_fields(page_key: str, values: dict[str, str]) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for name in edit_fields(page_key):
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
        elif name in multi_fields(page_key):
            payload[name] = [part for part in raw.split("、") if part]
        else:
            payload[name] = raw
    return payload


class ScaleClient:
    def __init__(
        self,
        base_url: str,
        username: str,
        password: str,
        organ_code: str = "",
    ) -> None:
        self.base_url = base_url.rstrip("/") + "/"
        self.username = username
        self.password = password
        self.organ_code = organ_code

    async def list_completed_purchases(
        self, *, start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        return await self.list_purchases(start=start, end=end, state=1)

    async def list_incomplete_purchases(
        self, *, start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        return await self.list_purchases(start=start, end=end, state=0)

    async def list_purchases(
        self, *, start: datetime, end: datetime, state: int
    ) -> list[dict[str, Any]]:
        timeout = httpx.Timeout(20.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            token_resp = await client.post(
                urljoin(self.base_url, "api/token"),
                data={
                    "username": self.username,
                    "password": self.password,
                    "grant_type": "password",
                },
            )
            if token_resp.status_code >= 400:
                raise AppException(message="地磅登录失败", status_code=502)
            token = token_resp.json().get("access_token")
            if not token:
                raise AppException(message="地磅登录未返回凭证", status_code=502)
            headers = {"Authorization": f"Bearer {token}"}
            query = await client.get(
                urljoin(self.base_url, "api/SystemSet/Query/GetQuery1List"),
                params={"moduleName": "JL", "identifier": "Weight"},
                headers=headers,
            )
            query.raise_for_status()
            formats = query.json().get("result") or []
            if not formats:
                raise AppException(message="地磅磅单查询格式未配置", status_code=502)
            chosen = next(
                (
                    item
                    for item in formats
                    if isinstance(item, dict)
                    and str(item.get("Identifier") or "") == "Weight"
                ),
                formats[0] if isinstance(formats[0], dict) else {},
            )
            code = str(chosen.get("Code") or "")
            identifier = str(chosen.get("Identifier") or "Weight")
            rows: list[dict[str, Any]] = []
            page = 1
            while page <= 20:
                response = await client.get(
                    urljoin(self.base_url, "api/Query/Weight/GetWeightList"),
                    params={
                        "pageIndex": page,
                        "pageSize": 200,
                        "organCode": self.organ_code,
                        "bizSign": "P",
                        "state": state,
                        "timeFlag": 3,
                        "isBlankout": "false",
                        "isReturnGoodsSign": "false",
                        "transportSign": -1,
                        "startTime": start.astimezone(CHINA).strftime(
                            "%Y-%m-%d %H:%M:%S"
                        ),
                        "endTime": end.astimezone(CHINA).strftime("%Y-%m-%d %H:%M:%S"),
                        "identifier": identifier,
                        "code": code,
                    },
                    headers=headers,
                )
                response.raise_for_status()
                body = response.json()
                if body.get("errCode") not in (0, None):
                    raise AppException(
                        message=str(body.get("errMsg") or "地磅磅单查询失败"),
                        status_code=502,
                    )
                result = body.get("result") or {}
                batch = result.get("list") or []
                rows.extend(item for item in batch if isinstance(item, dict))
                total = int(result.get("total") or 0)
                if not batch or len(rows) >= total:
                    break
                page += 1
            return rows

    async def list_purchase_dispatches(
        self, *, start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        timeout = httpx.Timeout(20.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            token_resp = await client.post(
                urljoin(self.base_url, "api/token"),
                data={
                    "username": self.username,
                    "password": self.password,
                    "grant_type": "password",
                },
            )
            if token_resp.status_code >= 400:
                raise AppException(message="地磅登录失败", status_code=502)
            token = token_resp.json().get("access_token")
            if not token:
                raise AppException(message="地磅登录未返回凭证", status_code=502)
            headers = {"Authorization": f"Bearer {token}"}
            rows: list[dict[str, Any]] = []
            page = 1
            while page <= 20:
                response = await client.get(
                    urljoin(self.base_url, "api/Business/Dispatch/GetDispatchList"),
                    params={
                        "organCode": self.organ_code,
                        "pageIndex": page,
                        "pageSize": 100,
                        "bizSign": "P",
                        "bizType": "",
                        "state": "-1",
                        "auditSign": "-1",
                        "startTime": start.astimezone(CHINA).strftime(
                            "%Y-%m-%d %H:%M:%S"
                        ),
                        "endTime": end.astimezone(CHINA).strftime("%Y-%m-%d %H:%M:%S"),
                        "customName": "",
                        "materialName": "",
                        "carNumber": "",
                        "driverID": "",
                        "orderNo": "",
                        "planNo": "",
                        "carrierName": "",
                    },
                    headers=headers,
                )
                response.raise_for_status()
                body = response.json()
                if body.get("errCode") not in (0, None):
                    raise AppException(
                        message=str(body.get("errMsg") or "地磅派车查询失败"),
                        status_code=502,
                    )
                result = body.get("result")
                batch: list[dict[str, Any]] = []
                total = 0
                if isinstance(result, dict):
                    batch = [
                        item
                        for item in (result.get("list") or [])
                        if isinstance(item, dict)
                    ]
                    total = int(result.get("total") or body.get("totalCount") or 0)
                elif isinstance(result, list):
                    batch = [item for item in result if isinstance(item, dict)]
                    total = int(body.get("totalCount") or len(batch))
                rows.extend(batch)
                if not batch or len(rows) >= total:
                    break
                page += 1
            return rows


async def get_settings_row(session: AsyncSession) -> LiquidWeighNotifySettings:
    row = await session.scalar(
        select(LiquidWeighNotifySettings).where(
            LiquidWeighNotifySettings.is_deleted.is_(False)
        )
    )
    if row is None:
        row = LiquidWeighNotifySettings()
        session.add(row)
        await session.flush()
    return row


def settings_payload(row: LiquidWeighNotifySettings) -> dict[str, Any]:
    return {
        "enabled": row.enabled,
        "enabled_at": row.enabled_at.isoformat() if row.enabled_at else None,
        "scale_base_url": row.scale_base_url,
        "scale_username": row.scale_username,
        "scale_organ_code": row.scale_organ_code,
        "scale_password_configured": bool(row.encrypted_scale_password),
        "poll_interval_minutes": int(row.poll_interval_minutes or 5),
        "recipient_open_ids": list(row.recipient_open_ids or []),
        "recipient_chat_ids": list(row.recipient_chat_ids or []),
    }


async def save_settings(
    session: AsyncSession,
    *,
    enabled: bool,
    scale_base_url: str,
    scale_username: str,
    scale_organ_code: str,
    scale_password: str | None,
    poll_interval_minutes: int,
    recipient_open_ids: list[str],
    recipient_chat_ids: list[str],
) -> dict[str, Any]:
    row = await get_settings_row(session)
    turning_on = enabled and not row.enabled
    row.enabled = enabled
    if turning_on or (enabled and row.enabled_at is None):
        row.enabled_at = datetime.now(UTC)
    row.scale_base_url = scale_base_url.strip()
    row.scale_username = scale_username.strip()
    row.scale_organ_code = scale_organ_code.strip()
    if scale_password:
        row.encrypted_scale_password = encrypt_secret(scale_password)
    row.poll_interval_minutes = min(1440, max(1, int(poll_interval_minutes or 5)))
    row.recipient_open_ids = [
        item.strip() for item in recipient_open_ids if item.strip()
    ]
    row.recipient_chat_ids = [
        item.strip() for item in recipient_chat_ids if item.strip()
    ]
    await session.flush()
    return settings_payload(row)


async def _page_rows(service: WarehouseService, page_key: str) -> list[dict[str, Any]]:
    # 本地快照缺失时回退飞书，避免历史批号读空后从 001 重开。
    rows = await service._load_page_rows(page_key, force=False)
    return list(rows or [])


async def load_bitable_fields(
    session: AsyncSession, page_key: str
) -> dict[str, dict[str, Any]]:
    try:
        service = WarehouseService(session)
        config = await service.repo.get_page_feishu_config(page_key)
        if not config:
            return {}
        client = await service._get_material_client(config["app_token"])
        data = await client.request(
            "GET",
            (
                f"/bitable/v1/apps/{config['app_token']}"
                f"/tables/{config['table_id']}/fields"
            ),
            params={"page_size": 100},
        )
    except Exception:
        logger.exception("liquid weigh field schema unavailable")
        return {}
    if not isinstance(data, dict):
        return {}
    schema: dict[str, dict[str, Any]] = {}
    for item in data.get("items") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("field_name") or "")
        if not name:
            continue
        raw_options = ((item.get("property") or {}).get("options")) or []
        values = [
            str(option.get("name") or "").strip()
            for option in raw_options
            if isinstance(option, dict) and str(option.get("name") or "").strip()
        ]
        raw_type = item.get("type")
        try:
            field_type = int(raw_type) if raw_type is not None else None
        except (TypeError, ValueError):
            field_type = None
        schema[name] = {
            "type": field_type,
            "ui_type": item.get("ui_type"),
            "options": values,
        }
    return schema


async def load_field_options(
    session: AsyncSession, page_key: str
) -> dict[str, list[str]]:
    schema = await load_bitable_fields(session, page_key)
    return {
        name: list(item.get("options") or [])
        for name, item in schema.items()
        if item.get("options")
    }


async def load_card_options(
    session: AsyncSession,
    ticket: LiquidWeighTicket,
    field_schema: dict[str, dict[str, Any]] | None = None,
) -> dict[str, list[str]]:
    schema = field_schema or await load_bitable_fields(session, ticket.page_key)
    catalog = {
        name: list(item.get("options") or [])
        for name, item in schema.items()
        if item.get("options")
    }
    history: dict[str, list[str]] = {
        name: []
        for name in edit_fields(ticket.page_key)
        if field_control_kind(ticket.page_key, name, schema or None)
        in {"select", "multi"}
    }
    try:
        service = WarehouseService(session)
        rows = await _page_rows(service, ticket.page_key)
    except Exception:
        logger.exception("liquid weigh history options unavailable")
        rows = []
    material = (
        str((ticket.draft_fields or {}).get("物料名称") or "").strip()
        or (ticket.material_name or "").strip()
    )
    for row in rows:
        matched = material_matches(cell_text(row.get("物料名称")), material)
        for name in history:
            if (
                ticket.page_key == RAW_PAGE
                and name in MATERIAL_MATCH_FIELDS
                and not matched
            ):
                continue
            value = cell_text(row.get(name))
            if value and value not in history[name]:
                history[name].append(value)
    options: dict[str, list[str]] = {}
    for name in history:
        values: list[str] = []
        source = (
            history[name]
            if ticket.page_key == RAW_PAGE and name in MATERIAL_MATCH_FIELDS
            else (*(catalog.get(name) or []), *history[name])
        )
        for item in source:
            text = item.strip()
            if text and text not in values:
                values.append(text)
        current = str((ticket.draft_fields or {}).get(name) or "").strip()
        if current and current not in values:
            values = [current, *values]
        options[name] = values
    return options


async def resolve_typed_options(
    session: AsyncSession,
    ticket: LiquidWeighTicket,
    values: dict[str, str],
) -> dict[str, str]:
    schema = await load_bitable_fields(session, ticket.page_key)
    if not schema:
        return dict(values)
    options = await load_card_options(session, ticket, schema)
    resolved = dict(values)
    for name in edit_fields(ticket.page_key):
        kind = field_control_kind(ticket.page_key, name, schema or None)
        if kind not in {"select", "multi"} and name not in INPUT_MATCH_FIELDS:
            continue
        typed = (resolved.get(name) or "").strip()
        if not typed:
            continue
        catalog = list(options.get(name) or [])
        if not catalog:
            continue
        parts = (
            [part for part in typed.split("、") if part] if kind == "multi" else [typed]
        )
        matched: list[str] = []
        for part in parts:
            value, candidates = match_bitable_option(part, catalog)
            if candidates and not value:
                preview = "、".join(candidates[:5])
                raise AppException(
                    message=f"{name}匹配到多项，请写全称：{preview}",
                    status_code=400,
                )
            matched.append(value or part)
        resolved[name] = "、".join(matched)
    return resolved


async def _send_cards(
    session: AsyncSession,
    ticket: LiquidWeighTicket,
    settings: LiquidWeighNotifySettings,
) -> None:

    service = WarehouseService(session)
    config = await service.get_active_feishu_config()
    if config is None or not config.app_id or not config.encrypted_app_secret:
        raise AppException(message="仓储飞书应用未配置", status_code=400)
    secret = decrypt_secret(config.encrypted_app_secret)
    schema = await load_bitable_fields(session, ticket.page_key)
    card = render_card(
        ticket,
        field_options=await load_card_options(session, ticket, schema),
        field_schema=schema,
    )
    content = json.dumps(card, ensure_ascii=False)
    targets = notify_targets(settings)
    if not targets:
        raise AppException(message="未配置液体过磅通知接收群或接收人", status_code=400)
    already = set(ticket.sent_targets or [])
    pending_targets = [
        item for item in targets if target_key(item[0], item[1]) not in already
    ]
    sent = await _send_raw_cards(
        app_id=config.app_id,
        app_secret=secret,
        content=content,
        targets=pending_targets,
    )
    ticket.message_ids = [*(ticket.message_ids or []), *sent["message_ids"]]
    ticket.sent_targets = [*(ticket.sent_targets or []), *sent["targets"]]
    missing = [
        target_key(kind, receive_id)
        for kind, receive_id in targets
        if target_key(kind, receive_id) not in set(ticket.sent_targets or [])
    ]
    if not ticket.sent_targets:
        ticket.status = "failed"
        ticket.error_message = "飞书卡片发送失败"
    elif missing:
        ticket.status = "pending"
        ticket.error_message = "部分接收人未收到卡片，系统会重试"
    else:
        if ticket.status == "failed":
            ticket.status = "pending"
        ticket.error_message = None
    await session.flush()


async def _send_raw_cards(
    *,
    app_id: str,
    app_secret: str,
    content: str,
    targets: list[tuple[str, str]],
) -> dict[str, list[str]]:
    from app.platform.integrations.feishu.auth import (
        FeishuAuth,
        open_feishu_client,
    )

    token = await FeishuAuth.get_tenant_access_token(app_id, app_secret)
    message_ids: list[str] = []
    sent_targets: list[str] = []
    async with open_feishu_client(timeout=20) as client:
        for receive_type, receive_id in targets:
            response = await client.post(
                "https://open.feishu.cn/open-apis/im/v1/messages",
                params={"receive_id_type": receive_type},
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "receive_id": receive_id,
                    "msg_type": "interactive",
                    "content": content,
                },
            )
            body = response.json()
            message_id = (body.get("data") or {}).get("message_id")
            if body.get("code") == 0 and message_id:
                message_ids.append(str(message_id))
                sent_targets.append(target_key(receive_type, receive_id))
            else:
                logger.error(
                    "liquid weigh card send failed type=%s code=%s",
                    receive_type,
                    body.get("code"),
                )
    return {"message_ids": message_ids, "targets": sent_targets}


async def poll_new_tickets(session: AsyncSession) -> int:
    submitting = (
        await session.scalars(
            select(LiquidWeighTicket.id).where(
                LiquidWeighTicket.is_deleted.is_(False),
                LiquidWeighTicket.status == "submitting",
            )
        )
    ).all()
    for ticket_id in submitting:
        asyncio.get_running_loop().create_task(finish_submit(ticket_id))
    settings = await get_settings_row(session)
    if not settings.enabled or settings.enabled_at is None:
        return 0
    interval = max(1, int(settings.poll_interval_minutes or 5))
    if settings.last_polled_at is not None:
        elapsed = datetime.now(UTC) - settings.last_polled_at
        if elapsed.total_seconds() < interval * 60:
            return 0
    if not settings.scale_base_url or not settings.scale_username:
        return 0
    if not settings.encrypted_scale_password:
        return 0
    password = decrypt_secret(settings.encrypted_scale_password)
    client = ScaleClient(
        settings.scale_base_url,
        settings.scale_username,
        password,
        settings.scale_organ_code,
    )
    rows = await client.list_completed_purchases(
        start=settings.enabled_at, end=datetime.now(UTC)
    )
    open_rows = await client.list_incomplete_purchases(
        start=settings.enabled_at, end=datetime.now(UTC)
    )
    dispatches = await client.list_purchase_dispatches(
        start=settings.enabled_at - timedelta(days=2),
        end=datetime.now(UTC),
    )
    used_dispatch_codes: set[str] = set()
    service = WarehouseService(session)
    created = 0
    for row in [*open_rows, *rows]:
        if cell_text(row.get("Specification")) != TANK_SPEC:
            continue
        weight_code = cell_text(row.get("Code") or row.get("BizId"))
        material_name = cell_text(row.get("MaterialName"))
        if not weight_code or not material_name:
            continue
        occurred = scale_occurred_at(row)
        if occurred is None or occurred < settings.enabled_at.astimezone(CHINA):
            continue
        existing = await session.scalar(
            select(LiquidWeighTicket)
            .where(
                LiquidWeighTicket.weight_code == weight_code,
                LiquidWeighTicket.is_deleted.is_(False),
            )
            .with_for_update()
        )
        if existing is None and not weigh_dispatch_audited(
            row, dispatches, used_dispatch_codes
        ):
            continue
        if existing is not None:
            if existing.status == "submitting":
                if scale_net_kg(row):
                    remember_scale_net(existing, row)
                continue
            if scale_net_kg(row):
                await apply_completed_net(session, existing, row)
            if existing.status in {"submitted", "awaiting_weight"} and (
                not existing.cards_updated
            ):
                await _patch_cards(session, existing)
            elif existing.status in {"pending", "failed"}:
                if (
                    ticket_has_net(existing)
                    and existing.message_ids
                    and not existing.cards_updated
                ):
                    await _patch_cards(session, existing, submitted=False)
                missing = [
                    target_key(kind, receive_id)
                    for kind, receive_id in notify_targets(settings)
                    if target_key(kind, receive_id)
                    not in set(existing.sent_targets or [])
                ]
                if missing:
                    await _send_cards(session, existing, settings)
            continue
        created += await _create_tanker_ticket(
            session, service, settings, row, occurred
        )
    from app.modules.warehouse.solid_inbound import ingest_solid_rows

    created += await ingest_solid_rows(session, settings, rows)
    settings.last_polled_at = datetime.now(UTC)
    await session.flush()
    return created


async def _create_tanker_ticket(
    session: AsyncSession,
    service: WarehouseService,
    settings: LiquidWeighNotifySettings,
    row: dict[str, Any],
    occurred: datetime,
) -> int:
    material_name = cell_text(row.get("MaterialName"))
    page_key = route_page_key(material_name)
    table_name = (
        SUGAR_NAME if page_key == SUGAR_PAGE else normalize_material_name(material_name)
    )
    history_rows = await _page_rows(service, page_key)
    history_batches = []
    for item in history_rows:
        if page_key == RAW_PAGE and cell_text(item.get("物料名称")) != table_name:
            continue
        batch = cell_text(item.get("入库批号"))
        if batch:
            history_batches.append(batch)
    code = resolve_material_code(
        table_name,
        history_batches=history_batches,
        map_rows=await _page_rows(service, MAP_PAGE),
    )
    year_month = occurred.strftime("%y%m")
    serial = None
    batch_no = ""
    if code:
        pending = (
            await session.scalars(
                select(LiquidWeighTicket.serial).where(
                    LiquidWeighTicket.is_deleted.is_(False),
                    LiquidWeighTicket.material_code == code,
                    LiquidWeighTicket.year_month == year_month,
                    LiquidWeighTicket.serial.is_not(None),
                )
            )
        ).all()
        serial = next_serial(
            history_serials(history_batches, code, year_month)
            + [int(item) for item in pending if item is not None]
        )
        batch_no = format_batch(code, year_month, serial)
    ticket = LiquidWeighTicket(
        weight_code=cell_text(row.get("Code") or row.get("BizId")),
        page_key=page_key,
        status="pending",
        material_name=table_name,
        material_code=code,
        batch_no=batch_no,
        year_month=year_month,
        serial=serial,
        draft_fields=build_draft(page_key, row, batch_no),
        scale_snapshot={
            "car_number": cell_text(row.get("CarNumber")),
            "gross_tons": cell_text(row.get("Gross")),
            "net_tons": cell_text(row.get("Net")) if scale_net_kg(row) else "",
            "material_name": material_name,
            "save_time": cell_text(row.get("SaveTime") or row.get("GrossTime")),
        },
    )
    session.add(ticket)
    await session.flush()
    await _send_cards(session, ticket, settings)
    return 1


def remember_scale_net(ticket: LiquidWeighTicket, row: dict[str, Any]) -> str:
    kg = scale_net_kg(row)
    if not kg:
        return ""
    snapshot = dict(ticket.scale_snapshot or {})
    snapshot["net_tons"] = cell_text(row.get("Net"))
    if cell_text(row.get("Gross")):
        snapshot["gross_tons"] = cell_text(row.get("Gross"))
    ticket.scale_snapshot = snapshot
    return kg


async def apply_completed_net(
    session: AsyncSession,
    ticket: LiquidWeighTicket,
    row: dict[str, Any],
) -> None:
    kg = scale_net_kg(row)
    if not kg:
        return
    field = weight_field(ticket.page_key)
    draft = dict(ticket.draft_fields or {})
    previous_net = str((ticket.scale_snapshot or {}).get("net_tons") or "")
    remember_scale_net(ticket, row)
    if ticket.status == "submitted":
        return
    if ticket.status in {"pending", "failed"}:
        if draft.get(field) != kg or previous_net != cell_text(row.get("Net")):
            draft[field] = kg
            ticket.draft_fields = draft
            ticket.cards_updated = False
        return
    if ticket.status == "awaiting_weight" and ticket.feishu_record_id:
        await write_net_weight(session, ticket, kg)
        draft[field] = kg
        ticket.draft_fields = draft
        ticket.status = "submitted"
        ticket.cards_updated = False
        ticket.error_message = None


async def fill_net_after_submit(
    session: AsyncSession, ticket: LiquidWeighTicket
) -> None:
    if ticket.status != "awaiting_weight" or not ticket.feishu_record_id:
        return
    snapshot = ticket.scale_snapshot or {}
    kg = scale_net_kg({"Net": snapshot.get("net_tons")})
    if not kg:
        return
    await apply_completed_net(
        session,
        ticket,
        {
            "Net": snapshot.get("net_tons"),
            "Gross": snapshot.get("gross_tons"),
        },
    )


async def _refresh_batch_if_material_changed(
    session: AsyncSession,
    ticket: LiquidWeighTicket,
    values: dict[str, str],
) -> None:
    if ticket.page_key != RAW_PAGE:
        return
    new_name = normalize_material_name(values.get("物料名称") or ticket.material_name)
    submitted_batch = (values.get("入库批号") or "").strip()
    if new_name == ticket.material_name or submitted_batch != ticket.batch_no:
        return
    service = WarehouseService(session)
    history_batches = [
        cell_text(row.get("入库批号"))
        for row in await _page_rows(service, RAW_PAGE)
        if cell_text(row.get("物料名称")) == new_name and cell_text(row.get("入库批号"))
    ]
    code = resolve_material_code(
        new_name,
        history_batches=history_batches,
        map_rows=await _page_rows(service, MAP_PAGE),
    )
    if not code:
        values["入库批号"] = ""
        ticket.material_code = ""
        ticket.batch_no = ""
        ticket.serial = None
        return
    pending = (
        await session.scalars(
            select(LiquidWeighTicket.serial).where(
                LiquidWeighTicket.is_deleted.is_(False),
                LiquidWeighTicket.material_code == code,
                LiquidWeighTicket.year_month == ticket.year_month,
                LiquidWeighTicket.id != ticket.id,
                LiquidWeighTicket.serial.is_not(None),
            )
        )
    ).all()
    serial = next_serial(
        history_serials(history_batches, code, ticket.year_month)
        + [int(item) for item in pending if item is not None]
    )
    batch_no = format_batch(code, ticket.year_month, serial)
    values["入库批号"] = batch_no
    ticket.material_code = code
    ticket.batch_no = batch_no
    ticket.serial = serial
    ticket.material_name = new_name


async def submit_ticket(
    session: AsyncSession,
    ticket_id: UUID,
    values: dict[str, str],
    *,
    operator_open_id: str,
    operator_name: str,
) -> LiquidWeighTicket:
    ticket = await session.scalar(
        select(LiquidWeighTicket)
        .where(
            LiquidWeighTicket.id == ticket_id,
            LiquidWeighTicket.is_deleted.is_(False),
        )
        .with_for_update()
    )
    if ticket is None:
        raise AppException(message="入库卡片不存在", status_code=404)
    if ticket.status == "submitted":
        return ticket
    if ticket.status == "awaiting_weight":
        return ticket
    if ticket.status not in {"pending", "failed", "submitting"}:
        raise AppException(message="这张入库单当前不能提交", status_code=409)
    if not operator_name:
        raise AppException(message="无法识别提交人，请稍后重试", status_code=400)
    cleaned = {
        key: cell_text(values.get(key))
        for key in (
            *edit_fields(ticket.page_key),
            *(manual_field_name(name) for name in manual_entry_fields(ticket.page_key)),
        )
    }
    apply_manual_values(ticket.page_key, cleaned)
    cleaned = {key: cleaned.get(key, "") for key in edit_fields(ticket.page_key)}
    cleaned = await resolve_typed_options(session, ticket, cleaned)
    sync_sugar_month_day(ticket.page_key, cleaned)
    await _refresh_batch_if_material_changed(session, ticket, cleaned)
    if not cleaned.get("是否请检"):
        raise AppException(message="请选择是否请检", status_code=400)
    field = weight_field(ticket.page_key)
    has_net = ticket_has_net(ticket)
    if has_net:
        if not cleaned.get(field):
            cleaned[field] = str((ticket.draft_fields or {}).get(field) or "")
            if not cleaned[field]:
                cleaned[field] = scale_net_kg(
                    {"Net": (ticket.scale_snapshot or {}).get("net_tons")}
                )
    else:
        cleaned[field] = ""
    person = person_field(ticket.page_key)
    cleaned[person] = operator_name
    fields = feishu_fields(ticket.page_key, cleaned)
    fields[person] = operator_name
    service = WarehouseService(session)
    config = await service.repo.get_page_feishu_config(ticket.page_key)
    if not config:
        raise AppException(message="液体入库表尚未绑定", status_code=400)
    client = await service._get_material_client(config["app_token"])
    if not ticket.feishu_record_id:
        existing_id = await find_record_by_batch(
            client,
            config["app_token"],
            config["table_id"],
            cleaned.get("入库批号") or ticket.batch_no,
        )
        if existing_id and existing_id != (ticket.feishu_record_id or ""):
            if not ticket.material_code:
                raise AppException(
                    message="入库批号已存在，请改批号后重试", status_code=409
                )
            history_batches = [
                cell_text(row.get("入库批号"))
                for row in await _page_rows(service, ticket.page_key)
                if cell_text(row.get("入库批号"))
            ]
            pending = (
                await session.scalars(
                    select(LiquidWeighTicket.serial).where(
                        LiquidWeighTicket.is_deleted.is_(False),
                        LiquidWeighTicket.material_code == ticket.material_code,
                        LiquidWeighTicket.year_month == ticket.year_month,
                        LiquidWeighTicket.id != ticket.id,
                        LiquidWeighTicket.serial.is_not(None),
                    )
                )
            ).all()
            serial = next_serial(
                history_serials(
                    history_batches, ticket.material_code, ticket.year_month
                )
                + [int(item) for item in pending if item is not None]
            )
            cleaned["入库批号"] = format_batch(
                ticket.material_code, ticket.year_month, serial
            )
            ticket.batch_no = cleaned["入库批号"]
            ticket.serial = serial
            fields = feishu_fields(ticket.page_key, cleaned)
            fields[person] = operator_name
            existing_id = ""
        ticket.feishu_record_id = existing_id or await create_inbound_record(
            client,
            config["app_token"],
            config["table_id"],
            ticket.page_key,
            fields,
        )
    ticket.draft_fields = cleaned
    ticket.status = "submitted" if has_net else "awaiting_weight"
    ticket.submitted_by_open_id = operator_open_id
    ticket.error_message = None
    ticket.cards_updated = False
    await session.commit()
    await session.refresh(ticket)
    await fill_net_after_submit(session, ticket)
    if ticket.status == "submitted" and ticket_has_net(ticket):
        await session.commit()
    await _patch_cards(session, ticket)
    return ticket


async def write_net_weight(
    session: AsyncSession, ticket: LiquidWeighTicket, kg: str
) -> None:
    service = WarehouseService(session)
    config = await service.repo.get_page_feishu_config(ticket.page_key)
    if not config or not ticket.feishu_record_id:
        raise AppException(message="液体入库表尚未绑定", status_code=400)
    client = await service._get_material_client(config["app_token"])
    field = weight_field(ticket.page_key)
    await client.request(
        "PUT",
        (
            f"/bitable/v1/apps/{config['app_token']}"
            f"/tables/{config['table_id']}/records/{ticket.feishu_record_id}"
        ),
        json_body={"fields": {field: float(Decimal(kg))}},
    )


async def _patch_cards(
    session: AsyncSession,
    ticket: LiquidWeighTicket,
    *,
    submitted: bool | None = None,
) -> None:
    from app.platform.integrations.feishu.auth import (
        FeishuAuth,
        open_feishu_client,
    )

    service = WarehouseService(session)
    config = await service.get_active_feishu_config()
    if config is None or not config.encrypted_app_secret:
        return
    secret = decrypt_secret(config.encrypted_app_secret)
    token = await FeishuAuth.get_tenant_access_token(config.app_id, secret)
    locked = (
        ticket.status in {"submitted", "awaiting_weight"}
        if submitted is None
        else submitted
    )
    if locked:
        card = render_card(ticket, submitted=True)
    else:
        schema = await load_bitable_fields(session, ticket.page_key)
        card = render_card(
            ticket,
            submitted=False,
            field_options=await load_card_options(session, ticket, schema),
            field_schema=schema,
        )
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
                    "liquid weigh card patch failed message=%s code=%s",
                    message_id,
                    body.get("code"),
                )
    ticket.cards_updated = updated and bool(ticket.message_ids)
    if not ticket.cards_updated and ticket.status in {"submitted", "awaiting_weight"}:
        ticket.error_message = "入库已写入，卡片更新失败，系统会重试"
    await session.commit()


async def refresh_liquid_card(
    value: dict[str, Any], action: dict[str, Any]
) -> dict[str, Any]:
    try:
        parsed_id = UUID(str(value.get("ticket_id")))
    except ValueError:
        return {"toast": {"type": "error", "content": "卡片参数无效"}}
    from app.core.database import async_session_factory

    async with async_session_factory() as session:
        ticket = await session.scalar(
            select(LiquidWeighTicket)
            .where(
                LiquidWeighTicket.id == parsed_id,
                LiquidWeighTicket.is_deleted.is_(False),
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
        if ticket.status == "awaiting_weight":
            return {
                "toast": {"type": "info", "content": "基础信息已提交，等待二磅净重"},
                "card": {"type": "raw", "data": render_card(ticket, submitted=True)},
            }
        form_value = action.get("form_value")
        form: dict[str, Any] = form_value if isinstance(form_value, dict) else {}
        cleaned = {
            key: str((ticket.draft_fields or {}).get(key) or "")
            for key in edit_fields(ticket.page_key)
        }
        for key, val in form.items():
            cleaned[str(key)] = cell_text(val)
        typed = cell_text(action.get("input_value") or action.get("option"))
        field = str(value.get("field") or "")
        if field and typed:
            cleaned[field] = typed
        apply_manual_values(ticket.page_key, cleaned)
        try:
            cleaned = await resolve_typed_options(session, ticket, cleaned)
        except AppException as exc:
            return {"toast": {"type": "error", "content": exc.message}}
        await _refresh_batch_if_material_changed(session, ticket, cleaned)
        ticket.material_name = normalize_material_name(
            cleaned.get("物料名称") or ticket.material_name
        )
        if not ticket_has_net(ticket):
            cleaned[weight_field(ticket.page_key)] = ""
        ticket.draft_fields = {
            key: cleaned.get(key, "") for key in edit_fields(ticket.page_key)
        }
        await session.commit()
        schema = await load_bitable_fields(session, ticket.page_key)
        return {
            "toast": {"type": "info", "content": "已按物料更新"},
            "card": {
                "type": "raw",
                "data": render_card(
                    ticket,
                    field_options=await load_card_options(session, ticket, schema),
                    field_schema=schema,
                ),
            },
        }


async def handle_liquid_weigh_card_action(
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
    if value.get("kind") == "liquid_weigh_field":
        return await refresh_liquid_card(value, action)
    ticket_id = value.get("ticket_id")
    try:
        parsed_id = UUID(str(ticket_id))
    except ValueError:
        return {"toast": {"type": "error", "content": "卡片参数无效"}}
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
            select(LiquidWeighTicket)
            .where(
                LiquidWeighTicket.id == parsed_id,
                LiquidWeighTicket.is_deleted.is_(False),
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
        if ticket.status == "awaiting_weight":
            return {
                "toast": {"type": "info", "content": "基础信息已提交，等待二磅净重"},
                "card": {"type": "raw", "data": render_card(ticket, submitted=True)},
            }
        if ticket.status == "submitting":
            return {"toast": {"type": "info", "content": "正在写入入库表，请稍候"}}
        cleaned = {}
        for key, val in form.items():
            text = cell_text(val)
            if str(key) in DATE_FIELDS:
                parsed = parse_scale_time(text)
                text = parsed.strftime("%Y-%m-%d") if parsed else text
            cleaned[str(key)] = text
        apply_manual_values(ticket.page_key, cleaned)
        try:
            cleaned = await resolve_typed_options(session, ticket, cleaned)
        except AppException as exc:
            return {"toast": {"type": "error", "content": exc.message}}
        sync_sugar_month_day(ticket.page_key, cleaned)
        if not cleaned.get("是否请检"):
            return {"toast": {"type": "error", "content": "请选择是否请检"}}
        if not ticket_has_net(ticket):
            cleaned[weight_field(ticket.page_key)] = ""
        try:
            feishu_fields(ticket.page_key, cleaned)
        except AppException as exc:
            return {"toast": {"type": "error", "content": exc.message}}
        ticket.draft_fields = {
            key: cleaned.get(key, "") for key in edit_fields(ticket.page_key)
        }
        ticket.status = "submitting"
        ticket.submitted_by_open_id = open_id
        ticket.error_message = None
        has_net = ticket_has_net(ticket)
        await session.commit()
    # 飞书写入可能超过卡片回调的 2.9 秒，先回执再落库，避免超时后重复写入。
    asyncio.get_running_loop().create_task(finish_submit(parsed_id))
    toast = "已收到，正在写入入库表" if has_net else "已收到，正在写入基础信息"
    return {"toast": {"type": "info", "content": toast}}


async def finish_submit(ticket_id: UUID) -> None:
    from app.core.database import async_session_factory

    async with async_session_factory() as session:
        ticket = await session.scalar(
            select(LiquidWeighTicket)
            .where(
                LiquidWeighTicket.id == ticket_id,
                LiquidWeighTicket.is_deleted.is_(False),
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
            logger.exception("liquid weigh card submit failed")
            async with async_session_factory() as retry:
                failed = await retry.get(LiquidWeighTicket, ticket_id)
                if failed is None:
                    return
                if failed.feishu_record_id:
                    failed.status = (
                        "submitted" if ticket_has_net(failed) else "awaiting_weight"
                    )
                    failed.cards_updated = False
                    failed.error_message = "入库已写入，卡片更新失败，系统会重试"
                    if failed.status == "awaiting_weight":
                        await fill_net_after_submit(retry, failed)
                elif failed.status == "submitting":
                    failed.status = "pending"
                    failed.error_message = (
                        exc.message
                        if isinstance(exc, AppException)
                        else "写入液体入库表失败，请稍后重试"
                    )
                await retry.commit()


async def find_record_by_batch(
    client: Any,
    app_token: str,
    table_id: str,
    batch_no: str,
) -> str:
    if not batch_no:
        return ""
    data = await client.request(
        "GET",
        f"/bitable/v1/apps/{app_token}/tables/{table_id}/records",
        params={
            "page_size": 1,
            "filter": f'CurrentValue.[入库批号]="{batch_no}"',
        },
    )
    items = (data or {}).get("items") or []
    if not items or not isinstance(items[0], dict):
        return ""
    return str(items[0].get("record_id") or "")


async def create_inbound_record(
    client: Any,
    app_token: str,
    table_id: str,
    page_key: str,
    fields: dict[str, Any],
) -> str:
    path = f"/bitable/v1/apps/{app_token}/tables/{table_id}/records"
    try:
        data = await client.request("POST", path, json_body={"fields": fields})
    except Exception as exc:
        if "Select" not in str(exc) and "option" not in str(exc).lower():
            raise
        for name in (
            *select_fields(page_key),
            *open_fields(page_key),
            person_field(page_key),
        ):
            value = fields.get(name)
            if isinstance(value, str) and value:
                await ensure_select_option(client, app_token, table_id, name, value)
        data = await client.request("POST", path, json_body={"fields": fields})
    record = data.get("record") if isinstance(data, dict) else None
    record_id = str(record.get("record_id") or "") if isinstance(record, dict) else ""
    if not record_id:
        raise AppException(message="写入液体入库表失败，请稍后重试", status_code=502)
    return record_id


async def ensure_select_option(
    client: Any,
    app_token: str,
    table_id: str,
    field_name: str,
    option_name: str,
) -> None:
    data = await client.request(
        "GET",
        f"/bitable/v1/apps/{app_token}/tables/{table_id}/fields",
        params={"page_size": 100},
    )
    for item in (data or {}).get("items") or []:
        if not isinstance(item, dict) or item.get("field_name") != field_name:
            continue
        options = [
            option
            for option in ((item.get("property") or {}).get("options") or [])
            if isinstance(option, dict)
        ]
        field_type = item.get("type")
        if field_type not in {FIELD_TYPE_SINGLE_SELECT, FIELD_TYPE_MULTI_SELECT}:
            return
        if any(str(option.get("name") or "") == option_name for option in options):
            return
        field_id = str(item.get("field_id") or "")
        if not field_id:
            return
        options.append({"name": option_name})
        await client.request(
            "PUT",
            f"/bitable/v1/apps/{app_token}/tables/{table_id}/fields/{field_id}",
            json_body={
                "field_name": field_name,
                "type": field_type,
                "property": {"options": options},
            },
        )
        return


async def _operator_name(session: AsyncSession, open_id: str) -> str:
    if not open_id:
        return ""
    try:
        from app.platform.integrations.feishu.auth import (
            FeishuAuth,
            open_feishu_client,
        )

        service = WarehouseService(session)
        config = await service.get_active_feishu_config()
        if config is not None and config.app_id and config.encrypted_app_secret:
            secret = decrypt_secret(config.encrypted_app_secret)
            token = await FeishuAuth.get_tenant_access_token(config.app_id, secret)
            async with open_feishu_client(timeout=15) as client:
                response = await client.get(
                    f"https://open.feishu.cn/open-apis/contact/v3/users/{open_id}",
                    params={"user_id_type": "open_id"},
                    headers={"Authorization": f"Bearer {token}"},
                )
                body = response.json()
                user = ((body.get("data") or {}).get("user")) or {}
                name = str(user.get("name") or "").strip()
                if body.get("code") == 0 and name:
                    return name
    except Exception:
        logger.exception("liquid weigh operator name lookup failed")
    from app.modules.hr.public_api import list_active_feishu_contacts

    contacts = await list_active_feishu_contacts(session, limit=500)
    if not contacts:
        return ""
    for item in contacts:
        if item.get("open_id") == open_id:
            return str(item.get("name") or "")
    return ""
