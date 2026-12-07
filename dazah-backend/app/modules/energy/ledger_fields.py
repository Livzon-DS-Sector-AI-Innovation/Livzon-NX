"""Stable business identities and the physical columns of each source workbook."""

import hashlib
import re
from collections import Counter
from typing import TYPE_CHECKING, Literal

from openpyxl.utils.cell import get_column_letter
from pydantic import JsonValue

from app.modules.energy.ledger_source_policy import (
    SOURCE_CATEGORIES,
    input_column_allowed,
)
from app.modules.energy.ledger_source_policy import canonical_sheet as canonical_sheet

FILTER_202_LABEL = "202过滤(月底抄表)"
DEVELOPMENT_FIELD_PREFIX = re.compile(r"^\s*(?:开发验证[\s·•:：\-–—]*)+")
FIELD_DISPLAY_SUFFIX = re.compile(r"(?:\s*(?:〔[A-Z]+列〕|[（(]原表数值单位[）)]))+$")

# These older 循环水码 U:AG definitions were copied from steam meters.
LEGACY_CIRCULATION_LABELS = (
    "固废站主管",
    "203-3车间",
    "污水车间",
    "201车间直供",
    "MVR车间",
    "锅炉除氧器加热",
    "西动力采暖",
    "203-2色氨酸过滤",
    "热动站总管",
    "大地蒸汽(外用表)",
    "大地蒸汽(内用表)",
    "空压机余热回收总表",
    "防爆区余热回收",
)

if TYPE_CHECKING:
    from app.modules.energy.ledger_schemas import MeterDefinition, RuleDefinition


def normalize_label(label: str) -> str:
    value = re.sub(r"\s+", "", label).replace("（", "(").replace("）", ")")
    return value.replace("(-5℃)", "-5℃")


def workbook_field_label(label: str) -> str:
    return FIELD_DISPLAY_SUFFIX.sub("", DEVELOPMENT_FIELD_PREFIX.sub("", label).strip())


def business_key(sheet: str, label: str, duplicate_column: int | None = None) -> str:
    identity = f"{canonical_sheet(sheet)}|{normalize_label(label)}"
    if duplicate_column is not None:
        identity += f"|column:{duplicate_column}"
    return "field_" + hashlib.sha256(identity.encode()).hexdigest()[:24]


def definition_label(definition: "MeterDefinition | RuleDefinition") -> str:
    return workbook_field_label(definition.name.rsplit("·", 1)[-1])


def definition_key(definition: "MeterDefinition | RuleDefinition") -> str:
    suffix = FIELD_DISPLAY_SUFFIX.search(definition.name)
    duplicate = getattr(definition, "source_label_repeated", False) or (
        suffix is not None and "列〕" in suffix.group()
    )
    return business_key(
        definition.source_sheet,
        definition_label(definition),
        definition.source_column if duplicate else None,
    )


def reading_frequency(
    sheet: str, label: str, configured: Literal["daily", "monthly"]
) -> Literal["daily", "monthly"]:
    # October's 饮用水码 F column supplies consecutive-day differences in 饮用水量 H.
    if sheet == "饮用水码" and normalize_label(label) == FILTER_202_LABEL:
        return "daily"
    return configured


def is_legacy_circulation_meter(definition: "MeterDefinition") -> bool:
    index = (definition.source_column or 0) - 21
    return (
        definition.source_sheet == "循环水码"
        and 0 <= index < len(LEGACY_CIRCULATION_LABELS)
        and normalize_label(definition_label(definition))
        == LEGACY_CIRCULATION_LABELS[index]
    )


def workbook_meter_name(definition: "MeterDefinition") -> str:
    legacy = "102-2车间(色氨酸烘干和去甲使用)"
    if (
        definition.source_sheet == "蒸汽码"
        and definition.source_column == 6
        and normalize_label(definition_label(definition)) == legacy
    ):
        prefix, separator, _ = definition.name.rpartition("·")
        return f"{prefix}{separator}102-2车间(色氨酸烘干使用)"
    return definition.name


def is_workshop_102_air(definition: "RuleDefinition") -> bool:
    return (
        definition.category == "air"
        and normalize_label(definition_label(definition)) == "压缩空气"
        and (
            definition.source_sheet == "102-1车间"
            or (
                not definition.source_sheet
                and definition.name.endswith("102-1车间·压缩空气")
            )
        )
    )


def build_field_mappings(payload: dict[str, JsonValue]) -> list[dict[str, JsonValue]]:
    """Link business fields to exact source columns; formulas stay in source_grid."""
    sheets = payload.get("sheets")
    if not isinstance(sheets, list):
        return []
    result: list[dict[str, JsonValue]] = []
    for sheet in sheets:
        if not isinstance(sheet, dict):
            continue
        name, headers, grid = (
            sheet.get("name"),
            sheet.get("headers"),
            sheet.get("source_grid", []),
        )
        if (
            not isinstance(name, str)
            or not isinstance(headers, list)
            or not isinstance(grid, list)
        ):
            continue
        labels = [
            normalize_label(workbook_field_label(str(label or ""))) for label in headers
        ]
        counts = Counter(labels)
        computed: dict[int, list[JsonValue]] = {}
        for row_index, row in enumerate(grid, 1):
            if not isinstance(row, list):
                continue
            for column, value in enumerate(row, 1):
                if isinstance(value, str) and value.startswith("="):
                    computed.setdefault(column, []).append(
                        f"{get_column_letter(column)}{row_index}"
                    )
        for column, label in enumerate(labels, 1):
            if column < 2 or (not label and column not in computed):
                continue
            unnamed = not label
            if unnamed:
                label = f"未命名计算列({get_column_letter(column)})"
            detached = name in {"冰水码", "循环水码"} and any(
                not labels[index] and not labels[index + 1]
                for index in range(1, column - 2)
            )
            excluded = detached or "大罐数量" in label
            result.append(
                {
                    "business_key": business_key(
                        name, label, column if counts[label] > 1 else None
                    ),
                    "business_sheet": canonical_sheet(name),
                    "business_name": label,
                    "source_sheet": name,
                    "source_column": column,
                    "source_column_letter": get_column_letter(column),
                    "source_label": str(headers[column - 1] or ""),
                    "kind": "excluded"
                    if excluded
                    else "reading"
                    if name in SOURCE_CATEGORIES
                    and input_column_allowed(name, headers, column, set(computed))
                    else "calculated"
                    if column in computed
                    else "literal",
                    "status": "excluded"
                    if excluded
                    else "missing_label"
                    if unnamed
                    else "duplicate_label"
                    if counts[label] > 1
                    else "mapped",
                    "reason": "空白分隔区后的字段须核对"
                    if detached
                    else "大罐数量不属于能源指标"
                    if excluded
                    else "原表无表头，保留公式，字段名称须核对"
                    if unnamed
                    else "同名表计按原列区分，移列须核对"
                    if counts[label] > 1
                    else "",
                    "formula_cells": computed.get(column, []),
                }
            )
    return result


def find_field(
    mappings: list[dict[str, JsonValue]], definition: "MeterDefinition | RuleDefinition"
) -> dict[str, JsonValue] | None:
    matches = [
        item
        for item in mappings
        if item.get("business_sheet") == canonical_sheet(definition.source_sheet)
        and item.get("business_name") == normalize_label(definition_label(definition))
        and item.get("kind") != "excluded"
    ]
    if len(matches) == 1:
        return matches[0]
    from app.modules.energy.ledger_schemas import MeterDefinition

    if not matches and (
        isinstance(definition, MeterDefinition)
        or "·" not in definition.name
        or bool(re.search(r"原表[A-Z]+列无表头", definition.name))
    ):
        # Manually named legacy configurations explicitly bound a column.
        return next(
            (
                item
                for item in mappings
                if item.get("source_sheet") == definition.source_sheet
                and item.get("source_column") == definition.source_column
                and item.get("kind") != "excluded"
                and (
                    not re.search(r"原表[A-Z]+列无表头", definition.name)
                    or item.get("status") == "missing_label"
                )
            ),
            None,
        )
    # Duplicate names are distinct meters; a column move cannot be guessed.
    return next(
        (
            item
            for item in matches
            if item.get("source_column") == definition.source_column
        ),
        None,
    )


def mapping_matches_column(
    mappings: list[dict[str, JsonValue]],
    definition: "MeterDefinition | RuleDefinition",
    sheet: str,
    column: int,
) -> bool:
    field = find_field(mappings, definition)
    return (
        field is not None
        and field.get("source_sheet") == sheet
        and field.get("source_column") == column
    )
