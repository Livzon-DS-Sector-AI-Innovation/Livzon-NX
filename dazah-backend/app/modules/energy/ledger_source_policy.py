"""Shared worksheet roles and manual-input boundaries for the energy ledger."""

import re

from pydantic import JsonValue

SOURCE_CATEGORIES = {
    "饮用水码": "drinking_water",
    "冰水码": "chilled_water",
    "蒸汽码": "steam",
    "循环水码": "circulating_water",
    "空气码": "air",
    "电量": "electricity",
}

DAILY_USAGE_SHEET = "日用量"
LEGACY_DAILY_USAGE_SHEET = "日总量"
USAGE_SHEETS = ("饮用水量", "蒸汽量", "冰水量", "空气量", "循环水量")
WORKSHOP_SHEETS = (
    "101车间",
    "102-1车间",
    "103-1车间",
    "103-2车间",
    "201-1车间",
    "201-2车间",
    "203-1车间",
    "203-2车间",
    "203-3车间",
)


def canonical_sheet(name: str) -> str:
    return LEGACY_DAILY_USAGE_SHEET if name == DAILY_USAGE_SHEET else name


def temperature(label: str) -> str:
    if re.search(r"-5\s*[°度℃]", label):
        return "-5℃"
    return "7℃" if re.search(r"7\s*[°度℃]", label) else ""


ELECTRICITY_CALCULATED_HEADERS = {
    "总计",
    "合计",
    "小计",
    "其他",
    "差额",
    "差值",
    "分表总和",
}


def calculated_columns(name: str, headers: list[JsonValue]) -> set[int]:
    """Identify derived electricity fields even when an export lost formulas."""
    return {
        index + 1
        for index, header in enumerate(headers)
        if name == "电量"
        and "".join(str(header or "").split()) in ELECTRICITY_CALCULATED_HEADERS
    }


def input_column_allowed(
    name: str, headers: list[JsonValue], column: int, computed: set[int]
) -> bool:
    if name not in SOURCE_CATEGORIES or not 2 <= column <= len(headers):
        return False
    label = str(headers[column - 1] or "").strip()
    if not label or "大罐数量" in label or column in computed:
        return False
    if column in calculated_columns(name, headers):
        return False
    # Detached columns after an empty block in water templates can be copied
    # fields from another energy type. Preserve them for review only.
    if name in {"循环水码", "冰水码"} and any(
        not str(headers[index] or "").strip()
        and not str(headers[index + 1] or "").strip()
        for index in range(1, column - 2)
    ):
        return False
    return True


def calculated_electricity_field(sheet: str, name: str) -> bool:
    label = "".join(name.split("·")[-1].split("〔")[0].split())
    return sheet == "电量" and label in ELECTRICITY_CALCULATED_HEADERS


def manual_input_allowed(
    sheet: str, name: str, reading_type: str, category: str = ""
) -> bool:
    if not sheet:
        return not (
            category == "electricity" and calculated_electricity_field("电量", name)
        )
    if sheet not in SOURCE_CATEGORIES or calculated_electricity_field(sheet, name):
        return False
    return reading_type == ("direct" if sheet == "电量" else "counter")
