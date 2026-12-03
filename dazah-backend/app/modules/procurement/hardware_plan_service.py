"""五金月计划库存核对与结果导出.

计划表按物料编码汇总（无编码时按物料描述+规格+单位）：同类物料不论几个部门申购都
合并成一项。库存抵扣口径（按批次入库日期分桶）：

- 入库不足 1 个月的批次不参与抵扣（新到货）；
- 入库 1~3 个月的批次只与本申报车间对齐：201-2 车间申报的只看 201-2 车间子表；
- 入库超过 3 个月的批次当全厂总库存，所有车间一起抵扣。

建议采购数量 = 合计请购 − 可抵扣库存。库存批次只经 warehouse.public_api 读取。
导出保持原表格式不变，只在末尾追加「库存情况」「建议采购数量」两列。只读，不落库。
"""

from __future__ import annotations

import io
import re
import time
from collections import OrderedDict, defaultdict
from copy import copy
from dataclasses import dataclass, field
from datetime import UTC, datetime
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
from app.modules.warehouse.public_api import HardwareStockLot

MatchType = Literal["code", "name"]

# 库存批次按入库日期分桶：近 1 个月不参与；1~3 个月只抵本车间；超 3 个月当全厂总库存。
_RECENT_MS = 30 * 24 * 60 * 60 * 1000
_OLD_MS = 90 * 24 * 60 * 60 * 1000

NO_STOCK_REMARK = "无库存"
NOT_SYNCED_MESSAGE = "仓储五金库存尚未同步，请先在仓储模块完成五金库存同步"
XLS_EXPORT_MESSAGE = "老版 .xls 无法原样导出，请用 Excel 另存为 .xlsx 后重新上传"
REMARK_COLUMN_TITLE = "库存情况"
SUGGEST_COLUMN_TITLE = "建议采购数量"

# 申购部门 → 仓储五金子表页面键。102 车间不分一/二（102 二车间兽药制剂无对应子表）；
# 污水处理/热动站/动力/研发中心/仓库按名称对齐。匹配不到的部门没有本车间子表。
_WORKSHOP_PAGE_BY_CODE: dict[str, str] = {
    "101-1": "hardware-101-1-workshop",
    "101-2": "hardware-101-2-workshop",
    "102": "hardware-102-workshop",
    "103": "hardware-103-workshop",
    "201-1": "hardware-201-1-workshop",
    "201-2": "hardware-201-2-workshop",
    "201-3": "hardware-201-3-workshop",
    "202": "hardware-202-workshop",
    "203": "hardware-203-workshop",
    "203-3": "hardware-203-3-workshop",
}
_DEPARTMENT_SITE_PAGES: tuple[tuple[str, str], ...] = (
    ("污水", "hardware-wastewater"),
    ("热动", "hardware-thermal-station"),
    ("动力", "hardware-power-department"),
    ("研发", "hardware-rd-center"),
    ("仓库", "hardware-warehouse"),
)
_WORKSHOP_CODE_PATTERN = re.compile(r"10[123]|20[1235]")
_ORDINAL_BY_CHAR = {"一": 1, "二": 2, "三": 3}
# 101/201 各有一/二/三三个子表；203 另有 203-3；102 只有一个子表（102 二车间无对应子表）
_ORDINAL_SUFFIX_CODES = {"101", "201", "203"}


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


def department_stock_page_key(department: str) -> str | None:
    """申报部门名 → 仓储五金子表页面键；匹配不到的部门返回 None。"""
    for token, page_key in _DEPARTMENT_SITE_PAGES:
        if token in department:
            return page_key
    code_match = _WORKSHOP_CODE_PATTERN.search(department)
    if code_match is None:
        return None
    code = code_match.group(0)
    ordinal = next(
        (v for char, v in _ORDINAL_BY_CHAR.items() if char in department), None
    )
    if ordinal:
        ordinal_key = f"{code}-{ordinal}" if code in _ORDINAL_SUFFIX_CODES else code
        if code == "102" and ordinal == 2:
            # 102 二车间（兽药制剂）没有对应子表
            return None
        return _WORKSHOP_PAGE_BY_CODE.get(ordinal_key)
    return _WORKSHOP_PAGE_BY_CODE.get(code)


async def check_hardware_plan(
    db: AsyncSession, *, content: bytes, extension: str, file_name: str
) -> HardwarePlanCheckResult:
    """解析上传的五金计划，按物料编码汇总并按口径核对库存，给出建议采购数量。"""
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

    # 库存随时在变，文件名标注核对时点，避免不同批次导出的结论被误以为一致。
    stamped = datetime.now(UTC).strftime("%Y%m%d_%H%M")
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
        return output.getvalue(), f"核对_{stamped}_{file_name}"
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
    lookup = await warehouse_public_api.get_hardware_stock_lots_by_material_codes(
        db, material_codes=codes, material_names=names
    )
    if lookup.synced_at is None:
        raise ProcurementOperationError(
            503, NOT_SYNCED_MESSAGE, ProcurementErrorCode.HARDWARE_STOCK_NOT_SYNCED
        )

    lots_by_code: defaultdict[str, list[HardwareStockLot]] = defaultdict(list)
    for lot in lookup.lots:
        lots_by_code[lot.material_code].append(lot)

    groups = [
        _check_group(group, lots_by_code, lookup.codes_by_name)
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


def _department_page_keys(departments: list[str]) -> set[str]:
    """组内各部门对应的本车间子表页面键（匹配不到的部门忽略）。"""
    pages = set()
    for department in departments:
        page_key = department_stock_page_key(department)
        if page_key:
            pages.add(page_key)
    return pages


@dataclass(frozen=True)
class _BucketedLots:
    """按入库日期分桶后的某编码批次（单位一致的才参与抵扣）。"""

    department_aged: dict[str, Decimal]
    plant_wide_aged: Decimal
    mismatch_total: Decimal
    mismatch_unit: str
    has_usable: bool


def _bucket_lots(
    lots: list[HardwareStockLot], plan_unit: str, department_pages: set[str]
) -> _BucketedLots:
    """把某编码的批次按入库日期与车间对齐分桶。

    不足 1 个月的新到货不参与；1~3 个月的批次只与申报车间对齐；超过 3 个月的
    批次当全厂总库存。单位与计划不一致的批次单独累计，不参与抵扣。
    """
    now_ms = int(time.time() * 1000)
    department_aged: defaultdict[str, Decimal] = defaultdict(Decimal)
    plant_wide_aged = Decimal(0)
    mismatch_total = Decimal(0)
    mismatch_unit = ""
    has_usable = False

    for lot in lots:
        quantity = lot.quantity
        if quantity is None or quantity <= 0:
            # 空行/已领完的批次（0 或负结存）不参与抵扣，也不置位"有库存"。
            continue
        unit = lot.unit or ""
        bucket = _inbound_bucket(lot.inbound_ms, now_ms)
        if unit and unit != plan_unit:
            # 单位不一致的库存单独累计，不计入任何抵扣桶。
            if bucket != "recent":
                mismatch_total += quantity
                mismatch_unit = mismatch_unit or unit
            continue
        if bucket == "recent":
            continue
        if bucket == "aged":
            plant_wide_aged += quantity
            has_usable = True
            continue
        # 1~3 个月：只与申报车间对齐（入库日期缺失的批次保守按本车间中期货处理）。
        if lot.page_key in department_pages:
            department_aged[lot.location] += quantity
            has_usable = True

    return _BucketedLots(
        department_aged=department_aged,
        plant_wide_aged=plant_wide_aged,
        mismatch_total=mismatch_total,
        mismatch_unit=mismatch_unit,
        has_usable=has_usable,
    )


def _inbound_bucket(
    inbound_ms: int | None, now_ms: int
) -> Literal["recent", "mid", "aged"]:
    """按入库日期分桶：近 1 个月 recent（不参与）、1~3 个月 mid、超 3 个月 aged。

    入库日期缺失的批次保守按 mid（本车间对齐）处理。
    """
    if inbound_ms is None:
        return "mid"
    if inbound_ms >= now_ms - _RECENT_MS:
        return "recent"
    if inbound_ms >= now_ms - _OLD_MS:
        return "mid"
    return "aged"


def _check_group(
    group: _Group,
    lots_by_code: defaultdict[str, list[HardwareStockLot]],
    codes_by_name: dict[str, tuple[str, ...]],
) -> HardwarePlanGroupRow:
    candidates = _name_candidates(group.items[0])
    code: str | None = group.material_code or None
    match_type: MatchType | None = "code" if code else None
    if code is None:
        code = _match_code_by_name(candidates, codes_by_name)
        if code is not None:
            match_type = "name"
    code_lots = lots_by_code.get(code or "", [])
    requested = _requested_quantity(group)
    department_pages = _department_page_keys(group.departments)
    buckets = _bucket_lots(code_lots, group.unit, department_pages)
    status, suggested, remark = _outcome(
        buckets,
        match_type,
        code,
        requested,
        group.unit,
        group.departments,
    )
    deductible = sum(buckets.department_aged.values(), Decimal(0))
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
                location=location,
                quantity=quantity,
                unit=group.unit,
            )
            for location, quantity in sorted(buckets.department_aged.items())
        ],
        stock_total=deductible + buckets.plant_wide_aged if group.unit else None,
        stock_unit=group.unit,
        stock_status=status,
        suggested_purchase=suggested,
        stock_remark=remark,
        matched_code=code,
        match_type=match_type,
    )


def _outcome(
    buckets: _BucketedLots,
    match_type: MatchType | None,
    code: str | None,
    requested: Decimal | None,
    plan_unit: str,
    plan_departments: list[str],
) -> tuple[HardwarePlanStockStatus, Decimal | None, str]:
    """得出核对结论、建议采购数量和说明文字。"""
    if match_type is None:
        return HardwarePlanStockStatus.UNVERIFIED, requested, "未核对：无物料编码"
    if not buckets.has_usable:
        if buckets.mismatch_total > 0:
            return (
                HardwarePlanStockStatus.UNIT_MISMATCH,
                requested,
                "库存单位与计划单位不一致，无法抵扣，请人工核对",
            )
        return HardwarePlanStockStatus.NO_STOCK, requested, NO_STOCK_REMARK

    details = _bucket_details(buckets, plan_unit)
    match_note = (
        f"，按物料描述匹配编码 {code}" if match_type == "name" and code else ""
    )
    deductible = sum(buckets.department_aged.values(), Decimal(0))
    deductible += buckets.plant_wide_aged
    if requested is None:
        return (
            HardwarePlanStockStatus.PARTIAL,
            None,
            f"可抵扣库存：{details}{match_note}；请购数量缺失，请人工核对建议采购量",
        )
    needed = requested - deductible
    if needed <= 0:
        return (
            HardwarePlanStockStatus.ENOUGH,
            Decimal(0),
            f"库存可抵扣本次请购：{details}{match_note}；无需采购",
        )
    if len(plan_departments) > 1:
        # 导出写回的是原表逐行，本行请购只是其中一个部门；多部门合并抵扣时
        # 必须写明全厂合计口径，否则按行核对会对不上数字。
        return (
            HardwarePlanStockStatus.PARTIAL,
            needed,
            f"全厂合计请购 {_format_amount(requested, plan_unit)}；"
            f"可抵扣库存：{details}{match_note}；"
            f"抵扣后还需采购 {_format_amount(needed, plan_unit)}",
        )
    return (
        HardwarePlanStockStatus.PARTIAL,
        needed,
        f"可抵扣库存：{details}{match_note}；"
        f"抵扣后还需采购 {_format_amount(needed, plan_unit)}",
    )


def _bucket_details(buckets: _BucketedLots, plan_unit: str) -> str:
    """可抵扣库存的构成：本车间 1~3 个月批次与全厂超 3 个月批次。"""
    details = "、".join(
        f"{location} {_format_number(quantity)}{plan_unit}"
        for location, quantity in sorted(buckets.department_aged.items())
    )
    if buckets.plant_wide_aged > 0:
        aged = (
            f"超3个月库存（全厂）合计 "
            f"{_format_number(buckets.plant_wide_aged)}{plan_unit}"
        )
        details = f"{details}、{aged}" if details else aged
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
