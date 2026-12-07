"""Fill missing unit prices in an uploaded spreadsheet.

表格不预设模板：先按表头关键词和数据特征识别物料、计价单位和单价列，
调用方可以回传 mapping 覆盖自动识别结果。回填只改目标列的值，其余单元格、
样式、合并单元格保持原样，并追加一个「匹配说明」工作表。
"""

from __future__ import annotations

import io
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from enum import Enum
from hashlib import sha256
from typing import Any
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from openpyxl import load_workbook
from openpyxl.cell.cell import Cell
from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl.workbook.workbook import Workbook
from openpyxl.worksheet.worksheet import Worksheet
from openpyxl.xml.constants import (
    ARC_CONTENT_TYPES,
    ARC_WORKBOOK_RELS,
    CONTYPES_NS,
    XLSM,
    XLSX,
    XLTM,
    XLTX,
)
from openpyxl.xml.functions import fromstring, tostring
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.modules.procurement.price_live_source import (
    LivePriceRecord,
    latest_live_prices_by_unit,
    list_live_prices,
)
from app.modules.procurement.price_service import with_history_vat
from app.modules.procurement.repository import (
    HistoricalUnitPrice,
    MaterialPriceRepository,
)

CODE_HEADER_PATTERN = re.compile(r"(物料)?(编码|编号|代码|料号)")
NAME_HEADER_PATTERN = re.compile(r"(物料)?(名称|说明|描述|品名|物品)")
PRICE_HEADER_PATTERN = re.compile(r"单价|价格")
QUANTITY_HEADER_PATTERN = re.compile(r"数量")
AMOUNT_HEADER_PATTERN = re.compile(r"金额|总价|合计")
UNIT_HEADERS = {
    "单位",
    "计量单位",
    "物料单位",
    "主单位",
    "基本单位",
    "采购单位",
    "报价单位",
    "价格单位",
    "单价单位",
    "计价单位",
    "unit",
    "uom",
}
CODE_VALUE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9\-_\.]{3,31}$")
HEADER_SCAN_ROWS = 15
PREVIEW_ROW_LIMIT = 200
NAME_MATCH_THRESHOLD = 0.6
MAX_NAME_CANDIDATES = 8
MAX_NAME_LOOKUPS = 300


MATCH_SOURCE_LABELS = {
    "live": "仓储实时入库",
    "history": "历史采购价",
    "name_fuzzy": "名称模糊匹配",
    "unmatched": "未匹配",
}


class PriceWorkbookFormat(Enum):
    XLSX = (
        ".xlsx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    XLSM = (".xlsm", "application/vnd.ms-excel.sheet.macroEnabled.12")

    def __init__(self, extension: str, media_type: str) -> None:
        self.extension = extension
        self.media_type = media_type


def price_workbook_format(file_bytes: bytes) -> PriceWorkbookFormat:
    """Use the package type, including for older exports with a mismatched suffix."""
    try:
        with io.BytesIO(file_bytes) as source, ZipFile(source) as archive:
            package = fromstring(archive.read(ARC_CONTENT_TYPES))
            if package.tag != f"{{{CONTYPES_NS}}}Types":
                raise ValueError("Invalid package content types")
    except (
        BadZipFile, KeyError, OSError, RuntimeError, SyntaxError, ValueError
    ) as exc:
        raise AppException(status_code=422, message="无法读取 Excel 工作簿") from exc

    workbook_types = {item.get("ContentType") for item in package} & {
        XLSX, XLSM, XLTX, XLTM
    }
    if workbook_types == {XLSX}:
        return PriceWorkbookFormat.XLSX
    if workbook_types == {XLSM}:
        return PriceWorkbookFormat.XLSM
    raise AppException(status_code=415, message="工作簿实际格式必须是 xlsx 或 xlsm")


@contextmanager
def _open_price_workbook(
    file_bytes: bytes, *, data_only: bool = False, keep_vba: bool = False
) -> Iterator[Workbook]:
    with io.BytesIO(file_bytes) as source:
        try:
            workbook = load_workbook(source, data_only=data_only, keep_vba=keep_vba)
        except (
            BadZipFile,
            InvalidFileException,
            KeyError,
            OSError,
            RuntimeError,
            SyntaxError,
            ValueError,
        ) as exc:
            raise AppException(
                status_code=422, message="无法读取 Excel 工作簿"
            ) from exc
        try:
            yield workbook
        finally:
            # Workbook.close() does not own the separate archive used to keep VBA.
            if workbook.vba_archive is not None:
                workbook.vba_archive.close()
            workbook.close()


def _remove_missing_vba_reference(output: io.BytesIO) -> bytes:
    """openpyxl adds a project relationship even to .xlsm files without VBA."""
    with ZipFile(output) as source, io.BytesIO() as corrected:
        with ZipFile(corrected, "w", compression=ZIP_DEFLATED) as result:
            for name in source.namelist():
                data: bytes | str = source.read(name)
                if name == ARC_WORKBOOK_RELS:
                    relationships = fromstring(data)
                    for entry in list(relationships):
                        if (entry.get("Type") or "").endswith("/vbaProject"):
                            relationships.remove(entry)
                    data = tostring(relationships)
                result.writestr(name, data)
        return corrected.getvalue()


@dataclass(frozen=True)
class ColumnMapping:
    sheet_name: str
    header_row: int
    code_column: int | None
    name_column: int | None
    price_column: int | None
    quantity_column: int | None = None
    amount_column: int | None = None
    unit_column: int | None = None
    workbook_digest: str | None = None

    @property
    def fillable(self) -> bool:
        return self.price_column is not None and (
            self.code_column is not None or self.name_column is not None
        )


@dataclass
class FillMatch:
    row_number: int
    material_code: str
    material_name: str
    material_unit: str = ""
    matched_code: str | None = None
    matched_name: str | None = None
    unit: str = ""
    unit_price: Decimal | None = None
    source: str = "unmatched"
    message: str = MATCH_SOURCE_LABELS["unmatched"]


@dataclass(frozen=True)
class FillPreview:
    mapping: ColumnMapping
    sheet_names: list[str]
    headers: list[str]
    matches: list[FillMatch]
    mapping_issue: str | None


def _select_worksheet(
    workbook: Workbook, sheet_name: str
) -> tuple[Worksheet, list[str]]:
    visible = {
        sheet.title: sheet
        for sheet in workbook.worksheets
        if sheet.sheet_state == "visible"
    }
    sheet_names = list(visible)
    if sheet_name:
        if sheet_name in visible:
            return visible[sheet_name], sheet_names
        raise AppException(status_code=422, message="所选工作表不存在或不可见")
    active = workbook.active
    if isinstance(active, Worksheet) and active.title in visible:
        return active, sheet_names
    if sheet_names:
        return visible[sheet_names[0]], sheet_names
    raise AppException(status_code=422, message="工作簿没有可见的可用工作表")


def _validate_mapping(worksheet: Worksheet, mapping: ColumnMapping) -> None:
    if not 1 <= mapping.header_row <= worksheet.max_row:
        raise AppException(status_code=422, message="指定的表头行超出工作表范围")
    columns = [
        column
        for column in (
            mapping.code_column,
            mapping.name_column,
            mapping.price_column,
            mapping.quantity_column,
            mapping.amount_column,
            mapping.unit_column,
        )
        if column is not None
    ]
    max_column = worksheet.max_column
    if any(not 1 <= column <= max_column for column in columns):
        raise AppException(status_code=422, message="指定的列超出工作表范围")
    if len(set(columns)) != len(columns):
        raise AppException(status_code=422, message="同一列不能设置为多个补价字段")


def _validate_workbook_digest(file_bytes: bytes, expected: str | None) -> str:
    digest = sha256(file_bytes).hexdigest()
    if expected is not None and expected != digest:
        raise AppException(status_code=422, message="工作簿已变更，请重新预览")
    return digest


def _merged_price_anchors(worksheet: Worksheet, column: int | None) -> set[int]:
    return {
        area.min_row for area in worksheet.merged_cells.ranges if area.min_col == column
    }


def _writable_price_cell(
    worksheet: Worksheet, row: int, column: int, merged_anchors: set[int]
) -> Cell | None:
    cell = worksheet.cell(row=row, column=column)
    return cell if isinstance(cell, Cell) and row not in merged_anchors else None


def _cell_text(worksheet: Worksheet, row: int, column: int | None) -> str:
    if column is None:
        return ""
    value = worksheet.cell(row=row, column=column).value
    if value is None:
        return ""
    return str(value).strip()


def _row_is_empty(worksheet: Worksheet, row: int, max_column: int) -> bool:
    return all(
        worksheet.cell(row=row, column=column).value in (None, "")
        for column in range(1, max_column + 1)
    )


def _header_score(values: list[Any]) -> int:
    text = " ".join(str(value) for value in values if value not in (None, ""))
    score = 0
    if CODE_HEADER_PATTERN.search(text):
        score += 3
    if NAME_HEADER_PATTERN.search(text):
        score += 2
    if PRICE_HEADER_PATTERN.search(text):
        score += 3
    if QUANTITY_HEADER_PATTERN.search(text) or AMOUNT_HEADER_PATTERN.search(text):
        score += 1
    return score


def _find_header_row(worksheet: Worksheet, max_column: int) -> int:
    best_row = 1
    best_key = (-1, -1)
    for row in range(1, min(HEADER_SCAN_ROWS, worksheet.max_row) + 1):
        values = [
            worksheet.cell(row=row, column=column).value
            for column in range(1, max_column + 1)
        ]
        non_empty = sum(1 for value in values if value not in (None, ""))
        key = (_header_score(values), non_empty)
        if key > best_key:
            best_key = key
            best_row = row
    return best_row


def _detect_code_column(
    worksheet: Worksheet,
    header_row: int,
    max_column: int,
    excluded: set[int],
) -> int | None:
    for column in range(1, max_column + 1):
        title = _cell_text(worksheet, header_row, column)
        if CODE_HEADER_PATTERN.search(title):
            return column
    # 表头认不出时按数据特征兜底：绝大多数单元格像编码。
    best: tuple[float, int] | None = None
    sample_rows = range(header_row + 1, min(header_row + 50, worksheet.max_row) + 1)
    for column in range(1, max_column + 1):
        if column in excluded:
            continue
        values = [
            _cell_text(worksheet, row, column)
            for row in sample_rows
            if _cell_text(worksheet, row, column)
        ]
        if len(values) < 3:
            continue
        ratio = sum(1 for value in values if CODE_VALUE_PATTERN.match(value)) / len(
            values
        )
        if ratio >= 0.6 and (best is None or ratio > best[0]):
            best = (ratio, column)
    return best[1] if best else None


def _detect_name_column(
    worksheet: Worksheet,
    header_row: int,
    max_column: int,
    excluded: set[int],
) -> int | None:
    for column in range(1, max_column + 1):
        if column in excluded:
            continue
        title = _cell_text(worksheet, header_row, column)
        if NAME_HEADER_PATTERN.search(title):
            return column
    # 兜底：剩余列中文本最长的一列。
    best: tuple[int, int] | None = None
    sample_rows = range(header_row + 1, min(header_row + 50, worksheet.max_row) + 1)
    for column in range(1, max_column + 1):
        if column in excluded:
            continue
        lengths = [
            len(_cell_text(worksheet, row, column))
            for row in sample_rows
            if _cell_text(worksheet, row, column)
        ]
        if len(lengths) < 3:
            continue
        longest = max(lengths)
        if longest >= 4 and (best is None or longest > best[0]):
            best = (longest, column)
    return best[1] if best else None


def _find_unit_columns(
    worksheet: Worksheet, header_row: int, max_column: int
) -> list[int]:
    return [
        column
        for column in range(1, max_column + 1)
        if _cell_text(worksheet, header_row, column).casefold() in UNIT_HEADERS
    ]


def detect_columns(worksheet: Worksheet) -> ColumnMapping:
    max_column = max(worksheet.max_column or 1, 1)
    header_row = _find_header_row(worksheet, max_column)

    code_column = None
    name_column = None
    price_column = None
    quantity_column = None
    amount_column = None
    unit_columns = _find_unit_columns(worksheet, header_row, max_column)
    for column in range(1, max_column + 1):
        title = _cell_text(worksheet, header_row, column)
        if not title or column in unit_columns:
            continue
        if price_column is None and PRICE_HEADER_PATTERN.search(title):
            price_column = column
        elif quantity_column is None and QUANTITY_HEADER_PATTERN.search(title):
            quantity_column = column
        elif amount_column is None and AMOUNT_HEADER_PATTERN.search(title):
            amount_column = column
        elif code_column is None and CODE_HEADER_PATTERN.search(title):
            code_column = column
        elif name_column is None and NAME_HEADER_PATTERN.search(title):
            name_column = column

    excluded = {
        column
        for column in (
            name_column, price_column, quantity_column, amount_column, *unit_columns
        )
        if column is not None
    }
    if code_column is None:
        code_column = _detect_code_column(worksheet, header_row, max_column, excluded)
    if name_column is None:
        if code_column:
            excluded.add(code_column)
        name_column = _detect_name_column(
            worksheet, header_row, max_column, excluded
        )

    return ColumnMapping(
        sheet_name=worksheet.title,
        header_row=header_row,
        code_column=code_column,
        name_column=name_column,
        price_column=price_column,
        quantity_column=quantity_column,
        amount_column=amount_column,
        unit_column=unit_columns[0] if len(unit_columns) == 1 else None,
    )


def _to_decimal(value: object) -> Decimal | None:
    if value is None:
        return None
    text = str(value).replace(",", "").replace("¥", "").replace("￥", "").strip()
    if not text:
        return None
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


def _normalize_name(value: str) -> str:
    return re.sub(r"[\s,，。;；:：*/\-—_（）()]+", "", value).lower()


def _similarity(left: str, right: str) -> float:
    return SequenceMatcher(None, _normalize_name(left), _normalize_name(right)).ratio()


def _apply_price(
    match: FillMatch,
    code: str,
    name: str,
    history: dict[str, HistoricalUnitPrice],
    live: dict[str, LivePriceRecord],
) -> None:
    if not history and not live:
        match.message = "物料编码无可用价格，请核对物料编码"
        return
    units = (history.keys() | live.keys()) - {""}
    unit = match.material_unit
    if unit:
        if unit not in units:
            match.message = "没有同单位价格，请核对原表单位"
            return
    elif len(units) == 1:
        unit = next(iter(units))
    else:
        match.message = (
            "物料有多个计价单位，请填写单位"
            if units
            else "价格记录缺少单位，请核对价格来源"
        )
        return

    live_price = live.get(unit)
    quote = live_price or history[unit]
    source = "live" if live_price is not None else "history"
    match.matched_code = code
    match.matched_name = quote.material_name or name
    match.unit = unit
    match.unit_price = quote.unit_price
    match.source = source if match.material_code else "name_fuzzy"
    match.message = MATCH_SOURCE_LABELS[source]
    if not match.material_code:
        match.message = f"{MATCH_SOURCE_LABELS['name_fuzzy']}（{match.message}）"


async def _match_by_name(
    repository: MaterialPriceRepository,
    name: str,
) -> tuple[tuple[str, str] | None, str | None]:
    candidates = await repository.find_price_codes_by_name(
        name, limit=MAX_NAME_CANDIDATES + 1
    )
    if len(candidates) > MAX_NAME_CANDIDATES:
        return None, "物料名称匹配范围过大，请填写物料编码"
    scored = [(_similarity(name, candidate[1]), candidate) for candidate in candidates]
    best_score, best = max(scored, key=lambda item: item[0], default=(0.0, None))
    if best is None or best_score < NAME_MATCH_THRESHOLD:
        return None, None
    best_code = best[0]
    if any(
        score == best_score and candidate[0] != best_code for score, candidate in scored
    ):
        return None, "物料名称匹配到多个编码，请填写物料编码"
    return best, None


async def preview_fill(
    db: AsyncSession,
    file_bytes: bytes,
    *,
    mapping: ColumnMapping | None = None,
    sheet_name: str = "",
) -> FillPreview:
    digest = _validate_workbook_digest(
        file_bytes, mapping.workbook_digest if mapping else None
    )
    with _open_price_workbook(file_bytes, data_only=True) as workbook:
        worksheet, sheet_names = _select_worksheet(
            workbook, mapping.sheet_name if mapping else sheet_name
        )
        max_column = max(worksheet.max_column or 1, 1)
        resolved = replace(
            mapping or detect_columns(worksheet),
            sheet_name=worksheet.title,
            workbook_digest=digest,
        )
        _validate_mapping(worksheet, resolved)
        mapping_issue = None
        if resolved.unit_column is None:
            unit_columns = _find_unit_columns(
                worksheet, resolved.header_row, max_column
            )
            if len(unit_columns) == 1:
                resolved = replace(resolved, unit_column=unit_columns[0])
                _validate_mapping(worksheet, resolved)
            elif unit_columns:
                mapping_issue = "检测到多个单位列，请指定单位列"
        if not resolved.fillable:
            mapping_issue = "请指定物料列与单价列"

        price_column = resolved.price_column
        merged_anchors = _merged_price_anchors(worksheet, price_column)
        blocked_rows: set[int] = set()
        matches: list[FillMatch] = []
        for row in range(resolved.header_row + 1, worksheet.max_row + 1):
            if _row_is_empty(worksheet, row, max_column):
                continue
            code = _cell_text(worksheet, row, resolved.code_column)
            name = _cell_text(worksheet, row, resolved.name_column)
            if not code and not name:
                continue
            message = mapping_issue or MATCH_SOURCE_LABELS["unmatched"]
            if (
                mapping_issue is None
                and price_column is not None
                and _writable_price_cell(worksheet, row, price_column, merged_anchors)
                is None
            ):
                blocked_rows.add(row)
                message = "单价单元格属于合并区域，保留原值"
            matches.append(
                FillMatch(
                    row_number=row,
                    material_code=code,
                    material_name=name,
                    material_unit=_cell_text(worksheet, row, resolved.unit_column),
                    message=message,
                )
            )
        headers = [
            _cell_text(worksheet, resolved.header_row, column)
            for column in range(1, max_column + 1)
        ]

    preview = FillPreview(resolved, sheet_names, headers, matches, mapping_issue)
    if mapping_issue:
        return preview

    repository = MaterialPriceRepository(db)
    names: dict[str, tuple[tuple[str, str] | None, str | None]] = {}
    targets: list[tuple[FillMatch, str, str]] = []
    for match in matches:
        if match.row_number in blocked_rows:
            continue
        code, name = match.material_code, match.material_name
        if not code:
            if name not in names and len(names) < MAX_NAME_LOOKUPS:
                names[name] = await _match_by_name(repository, name)
            candidate, reason = names.get(
                name, (None, "名称匹配次数超限，请补充物料编码后重试")
            )
            if candidate is None:
                match.message = reason or match.message
                continue
            code, name = candidate
        targets.append((match, code, name))

    if targets:
        codes = {code for _, code, _ in targets}
        history_by_code = await repository.latest_prices_by_unit(codes)
        # 历史均价为不含税价，补价口径与价格查询一致，统一折算为含税价
        history = {
            code: {
                unit: HistoricalUnitPrice(
                    material_name=price.material_name,
                    unit_price=(
                        with_history_vat(price.unit_price) or price.unit_price
                    ),
                )
                for unit, price in prices.items()
            }
            for code, prices in history_by_code.items()
        }
        live_records = await list_live_prices(db, material_codes=codes)
        live, _ = latest_live_prices_by_unit(live_records)
        for match, code, name in targets:
            _apply_price(match, code, name, history.get(code, {}), live.get(code, {}))
    return preview


def fill_workbook(
    file_bytes: bytes,
    *,
    mapping: ColumnMapping,
    matches: list[FillMatch],
    only_blank: bool = True,
    workbook_format: PriceWorkbookFormat | None = None,
) -> tuple[bytes, int]:
    """把匹配结果写入副本，返回 (文件字节, 实际写入单元格数)。"""
    if mapping.workbook_digest:
        _validate_workbook_digest(file_bytes, mapping.workbook_digest)
    selected_format = workbook_format or price_workbook_format(file_bytes)
    with _open_price_workbook(
        file_bytes, keep_vba=selected_format is PriceWorkbookFormat.XLSM
    ) as workbook:
        worksheet, _sheet_names = _select_worksheet(workbook, mapping.sheet_name)
        _validate_mapping(worksheet, mapping)
        price_column = mapping.price_column
        if price_column is None:
            raise ValueError("未识别到单价列，无法回填")
        merged_anchors = _merged_price_anchors(worksheet, price_column)
        note = workbook.create_sheet("匹配说明")
        note.append(
            [
                "行号",
                "原物料编码",
                "原物料名称",
                "匹配物料编码",
                "匹配物料名称",
                "单价",
                "来源",
                "说明",
                "原表单位",
                "计价单位",
                "写入结果",
            ]
        )
        written = 0
        for note_row, match in enumerate(matches, start=2):
            outcome = "未匹配，保留原值"
            if match.unit_price is not None:
                cell = _writable_price_cell(
                    worksheet, match.row_number, price_column, merged_anchors
                )
                if cell is None:
                    outcome = "合并单元格，保留原值"
                elif only_blank and cell.value not in (None, ""):
                    outcome = "已有单价，保留原值"
                else:
                    cell.value = float(match.unit_price)
                    cell.number_format = "0.00"
                    written += 1
                    outcome = "已写入"
            note.append(
                [
                    match.row_number,
                    match.material_code,
                    match.material_name,
                    match.matched_code or "",
                    match.matched_name or "",
                    float(match.unit_price) if match.unit_price is not None else "",
                    MATCH_SOURCE_LABELS.get(match.source, match.source),
                    match.message,
                    match.material_unit,
                    match.unit,
                    outcome,
                ]
            )
            for column in (2, 3, 4, 5, 9, 10):
                note.cell(note_row, column).data_type = "s"
        note.column_dimensions[get_column_letter(1)].width = 8
        note.column_dimensions[get_column_letter(3)].width = 36
        note.column_dimensions[get_column_letter(5)].width = 36

        with io.BytesIO() as output:
            workbook.save(output)
            if (
                workbook.vba_archive is not None
                and "xl/vbaProject.bin" not in workbook.vba_archive.namelist()
            ):
                return _remove_missing_vba_reference(output), written
            return output.getvalue(), written
