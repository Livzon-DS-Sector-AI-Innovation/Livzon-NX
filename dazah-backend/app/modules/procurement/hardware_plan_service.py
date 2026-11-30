"""五金月计划库存核对与结果导出.

计划表按物料编码汇总（无编码时按物料描述+规格+单位）：同类物料不论几个部门申购都
合并成一项，库存按各车间地点求和后抵扣请购数量，得出建议采购数量。库存只经
warehouse.public_api 读取。导出保持原表格式不变，只在末尾追加「库存情况」
「建议采购数量」两列。只读，不落库。
"""

from __future__ import annotations

import io
from collections import OrderedDict, defaultdict
from copy import copy
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.procurement.error_contract import (
    ProcurementErrorCode,
    ProcurementOperationError,
)
from app.modules.procurement.hardware_plan_parser import (
    HardwarePlanItem,
    HardwarePlanTable,
    parse_hardware_plan,
)
from app.modules.procurement.schemas import (
    HardwarePlanCheckResult,
    HardwarePlanGroupRow,
    HardwarePlanRecognizedBy,
    HardwarePlanStockLocation,
    HardwarePlanStockStatus,
)
from app.modules.warehouse import public_api as warehouse_public_api
from app.modules.warehouse.public_api import HardwareStockLocation as StockLocation

MatchType = Literal["code", "name"]

NO_STOCK_REMARK = "无库存，建议按计划采购"
NOT_SYNCED_MESSAGE = "仓储五金库存尚未同步，请先在仓储模块完成五金库存同步"
XLS_EXPORT_MESSAGE = "老版 .xls 无法原样导出，请用 Excel 另存为 .xlsx 后重新上传"
REMARK_COLUMN_TITLE = "库存情况"
SUGGEST_COLUMN_TITLE = "建议采购数量"


@dataclass
class _Group:
    """同一物料编码（或同一无编码物料）的若干计划行。"""

    key: str
    material_code: str
    material_name: str
    unit: str
    items: list[HardwarePlanItem] = field(default_factory=list)
    specs: list[str] = field(default_factory=list)
    departments: list[str] = field(default_factory=list)


def _group_key(item: HardwarePlanItem) -> str:
    """有编码按编码汇总；无编码按「描述 + 规格 + 单位」汇总，避免把不同物料合并。"""
    if item.material_code:
        return f"code:{item.material_code}|{item.unit}"
    return f"name:{item.material_name}|{item.spec}|{item.unit}"


async def check_hardware_plan(
    db: AsyncSession, *, content: bytes, extension: str, file_name: str
) -> HardwarePlanCheckResult:
    """解析上传的五金计划，按物料编码汇总并核对库存，给出建议采购数量。"""
    table = await parse_hardware_plan(content, extension=extension)
    result, _remarks = await _check_table(db, table, file_name=file_name)
    return result


async def render_hardware_plan_workbook(
    db: AsyncSession, *, content: bytes, extension: str, file_name: str
) -> tuple[bytes, str]:
    """在原表副本末尾追加「库存情况」「建议采购数量」两列，其余内容与格式保持不变。"""
    if extension == ".xls":
        raise ProcurementOperationError(
            422, XLS_EXPORT_MESSAGE, ProcurementErrorCode.INVALID_TABLE
        )
    table = await parse_hardware_plan(content, extension=extension)
    _result, remarks = await _check_table(db, table, file_name=file_name)

    workbook = load_workbook(io.BytesIO(content))
    try:
        worksheet = workbook[table.sheet_name]
        remark_column = (worksheet.max_column or 1) + 1
        suggest_column = remark_column + 1
        _write_header(worksheet, table.header_row, remark_column, REMARK_COLUMN_TITLE)
        _write_header(worksheet, table.header_row, suggest_column, SUGGEST_COLUMN_TITLE)
        for row_number, (remark, suggested) in remarks.items():
            worksheet.cell(row=row_number, column=remark_column, value=remark)
            if suggested is not None:
                worksheet.cell(
                    row=row_number,
                    column=suggest_column,
                    value=_excel_number(suggested),
                )
        worksheet.column_dimensions[get_column_letter(remark_column)].width = 48
        worksheet.column_dimensions[get_column_letter(suggest_column)].width = 14
        output = io.BytesIO()
        workbook.save(output)
        return output.getvalue(), f"核对_{file_name}"
    finally:
        workbook.close()


async def _check_table(
    db: AsyncSession, table: HardwarePlanTable, *, file_name: str
) -> tuple[HardwarePlanCheckResult, dict[int, tuple[str, Decimal | None]]]:
    """核对一张已解析的计划表；同时返回每个原表行号对应的（库存情况, 建议采购数量）。"""
    codes = {item.material_code for item in table.items if item.material_code}
    names = {
        candidate
        for item in table.items
        if not item.material_code
        for candidate in _name_candidates(item)
    }
    lookup = await warehouse_public_api.get_hardware_stock_by_material_codes(
        db, material_codes=codes, material_names=names
    )
    if lookup.synced_at is None:
        raise ProcurementOperationError(
            503, NOT_SYNCED_MESSAGE, ProcurementErrorCode.HARDWARE_STOCK_NOT_SYNCED
        )

    stock_by_code: defaultdict[str, list[StockLocation]] = defaultdict(list)
    for location in lookup.locations:
        stock_by_code[location.material_code].append(location)

    groups = [
        _check_group(group, stock_by_code, lookup.codes_by_name)
        for group in _group_items(table.items)
    ]
    statuses = [group.stock_status for group in groups]
    remarks = {
        row_number: (group.stock_remark, group.suggested_purchase)
        for group in groups
        for row_number in group.row_numbers
    }
    result = HardwarePlanCheckResult(
        file_name=file_name,
        sheet_name=table.sheet_name,
        title=table.title,
        period=table.period,
        recognized_by=HardwarePlanRecognizedBy(table.recognized_by),
        rows=groups,
        total_rows=len(table.items),
        group_count=len(groups),
        enough_groups=statuses.count(HardwarePlanStockStatus.ENOUGH),
        partial_groups=statuses.count(HardwarePlanStockStatus.PARTIAL),
        no_stock_groups=statuses.count(HardwarePlanStockStatus.NO_STOCK),
        unit_mismatch_groups=statuses.count(HardwarePlanStockStatus.UNIT_MISMATCH),
        unverified_groups=statuses.count(HardwarePlanStockStatus.UNVERIFIED),
        stock_synced_at=lookup.synced_at,
        unsynced_locations=list(lookup.unsynced_locations),
    )
    return result, remarks


def _group_items(items: tuple[HardwarePlanItem, ...]) -> list[_Group]:
    """按汇总键归并计划行，保持原表中的出现顺序。"""
    groups: OrderedDict[str, _Group] = OrderedDict()
    for item in items:
        key = _group_key(item)
        group = groups.get(key)
        if group is None:
            group = _Group(
                key=key,
                material_code=item.material_code,
                material_name=item.material_name,
                unit=item.unit,
            )
            groups[key] = group
        group.items.append(item)
        if item.spec and item.spec not in group.specs:
            group.specs.append(item.spec)
        if item.department and item.department not in group.departments:
            group.departments.append(item.department)
    return list(groups.values())


def _name_candidates(item: HardwarePlanItem) -> list[str]:
    """无编码行用来兜底的物料说明：先是物料描述本身，再是"物料描述,规格型号"。"""
    candidates = [item.material_name]
    if item.spec and item.spec not in item.material_name:
        candidates.append(f"{item.material_name},{item.spec}")
    return [candidate for candidate in candidates if candidate]


def _match_code_by_name(
    candidates: list[str], codes_by_name: dict[str, tuple[str, ...]]
) -> str | None:
    """物料说明只对应唯一一个有结存的物料编号时才采用；对应多个视为无法确定。"""
    for candidate in candidates:
        matched = codes_by_name.get(candidate)
        if matched:
            return matched[0] if len(matched) == 1 else None
    return None


def _requested_quantity(group: _Group) -> Decimal | None:
    """合计请购数量；组内有行缺数量时不算合计。"""
    quantities = [item.quantity for item in group.items]
    if any(quantity is None for quantity in quantities):
        return None
    known = [quantity for quantity in quantities if quantity is not None]
    return sum(known, Decimal(0))


def _check_group(
    group: _Group,
    stock_by_code: defaultdict[str, list[StockLocation]],
    codes_by_name: dict[str, tuple[str, ...]],
) -> HardwarePlanGroupRow:
    candidates = _name_candidates(group.items[0])
    code: str | None = group.material_code or None
    match_type: MatchType | None = "code" if code else None
    if code is None:
        code = _match_code_by_name(candidates, codes_by_name)
        if code is not None:
            match_type = "name"
    locations = stock_by_code.get(code or "", [])
    requested = _requested_quantity(group)
    status, suggested, remark = _outcome(
        locations, match_type, code, requested, group.unit
    )
    units = {location.unit for location in locations}
    single_unit = next(iter(units)) if len(units) == 1 else ""
    return HardwarePlanGroupRow(
        material_code=group.material_code,
        material_name=group.material_name,
        specs=list(group.specs),
        unit=group.unit,
        requested_quantity=requested,
        departments=list(group.departments),
        row_numbers=[item.row_number for item in group.items],
        stock_locations=[
            HardwarePlanStockLocation(
                location=location.location,
                quantity=location.quantity,
                unit=location.unit,
            )
            for location in locations
        ],
        stock_total=(
            sum((location.quantity for location in locations), Decimal(0))
            if single_unit
            else None
        ),
        stock_unit=single_unit,
        stock_status=status,
        suggested_purchase=suggested,
        stock_remark=remark,
        matched_code=code,
        match_type=match_type,
    )


def _outcome(
    locations: list[StockLocation],
    match_type: MatchType | None,
    code: str | None,
    requested: Decimal | None,
    plan_unit: str,
) -> tuple[HardwarePlanStockStatus, Decimal | None, str]:
    """得出核对结论、建议采购数量和说明文字。"""
    if match_type is None:
        return (
            HardwarePlanStockStatus.UNVERIFIED,
            requested,
            "未核对：无物料编码，建议按计划采购 "
            f"{_format_amount(requested, plan_unit)}",
        )
    if not locations:
        return (
            HardwarePlanStockStatus.NO_STOCK,
            requested,
            f"{NO_STOCK_REMARK} {_format_amount(requested, plan_unit)}",
        )

    details = _stock_details(locations)
    stock_units = {location.unit for location in locations}
    stock_unit = next(iter(stock_units)) if len(stock_units) == 1 else ""
    match_note = f"，按物料描述匹配编码 {code}" if match_type == "name" and code else ""

    # 库存单位与计划单位不一致（或库存单位本身不统一）时不能相减
    if stock_unit != plan_unit:
        return (
            HardwarePlanStockStatus.UNIT_MISMATCH,
            requested,
            f"有库存：{details}（库存单位与计划单位不一致，无法抵扣，请人工核对）"
            f"{match_note}；建议按计划采购 {_format_amount(requested, plan_unit)}",
        )
    stock_total = sum((location.quantity for location in locations), Decimal(0))
    if requested is None:
        return (
            HardwarePlanStockStatus.PARTIAL,
            None,
            f"有库存：{details}{match_note}；请购数量缺失，请人工核对建议采购量",
        )
    needed = requested - stock_total
    if needed <= 0:
        return (
            HardwarePlanStockStatus.ENOUGH,
            Decimal(0),
            f"有库存：{details}{match_note}；库存充足，无需采购",
        )
    return (
        HardwarePlanStockStatus.PARTIAL,
        needed,
        f"有库存：{details}{match_note}；库存不足，建议采购 "
        f"{_format_amount(needed, plan_unit)}",
    )


def _stock_details(locations: list[StockLocation]) -> str:
    """各库存地点的结存量，单位一致时附合计。"""
    details = "、".join(
        f"{location.location} {_format_number(location.quantity)}{location.unit}"
        for location in locations
    )
    units = {location.unit for location in locations}
    if len(units) == 1 and len(locations) > 1:
        total = sum((location.quantity for location in locations), Decimal(0))
        return f"{details}（合计 {_format_number(total)}{next(iter(units))}）"
    return details


def _format_number(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _format_amount(value: Decimal | None, unit: str) -> str:
    if value is None:
        return "（数量未知）"
    return f"{_format_number(value)}{unit}"


def _excel_number(value: Decimal) -> int | float:
    """写入 Excel 的数量：整数写整数，便于求和与筛选。"""
    return int(value) if value == value.to_integral_value() else float(value)


def _write_header(
    worksheet: Worksheet, header_row: int, column: int, title: str
) -> None:
    """在列标题行写入新列标题，样式沿用原表最后一个标题单元格。"""
    source = worksheet.cell(row=header_row, column=column - 1)
    target = worksheet.cell(row=header_row, column=column, value=title)
    # openpyxl 逐项样式赋值拿到的是 StyleProxy 且其 copy() 已标记弃用，
    # 这里复制内部样式索引，效果等同整份样式复制（字体/填充/边框/对齐/数字格式）。
    setattr(target, "_style", copy(getattr(source, "_style")))
