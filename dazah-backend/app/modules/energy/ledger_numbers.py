"""Load energy numbers by their workbook coordinates."""

import io
import re
from calendar import monthrange
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal, localcontext
from typing import TYPE_CHECKING
from uuid import UUID
from xml.etree.ElementTree import ParseError

import openpyxl
from openpyxl.utils.cell import get_column_letter
from openpyxl.utils.exceptions import InvalidFileException
from pydantic import BaseModel, JsonValue
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.modules.energy.ledger_calculations import Calculation
from app.modules.energy.ledger_fields import workbook_field_label
from app.modules.energy.ledger_models import EnergyImportBatch
from app.modules.energy.ledger_reconciliation import source_comparison
from app.modules.energy.ledger_schemas import (
    WorkbookCell,
    WorkbookColumn,
    WorkbookDataset,
    WorkbookDay,
    WorkbookNumberWrite,
    WorkbookReport,
)
from app.modules.energy.ledger_source_policy import (
    LEGACY_DAILY_USAGE_SHEET,
    SOURCE_CATEGORIES,
    WORKSHOP_SHEETS,
    canonical_sheet,
)

if TYPE_CHECKING:
    from app.modules.energy.ledger_service import EnergyLedgerService
    from app.modules.energy.ledger_sources import MonthlySource

NUMBER_IMPORT = "numbers"
NUMBER_IMPORT_VERSION = 5
NUMBER_TEXT_TRANSLATION = str.maketrans(
    "０１２３４５６７８９＋－−．，％（）",
    "0123456789+--.,%()",
)
NUMBER_TEXT = re.compile(
    r"[+-]?(?:(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]*)?|\.[0-9]+)"
    r"(?:[eE][+-]?[0-9]{1,3})?%?"
)


def _read_number(value: object) -> Decimal | None:
    if type(value) in (int, float):
        number = Decimal(str(value))
        return number if number.is_finite() else None
    if not isinstance(value, str):
        return None
    text = value.strip().translate(NUMBER_TEXT_TRANSLATION)
    if len(text) > 64:
        return None
    accounting = text.startswith("(") and text.endswith(")")
    if accounting:
        text = text[1:-1].strip()
        if text.startswith(("-", "+")):
            return None
    if not NUMBER_TEXT.fullmatch(text):
        return None
    number = Decimal(text.rstrip("%").replace(",", ""))
    if text.endswith("%"):
        with localcontext() as context:
            context.prec = 64
            number = number.scaleb(-2)
    if number.is_zero():
        return Decimal(0)
    if not Decimal("1e-324") <= number.copy_abs() <= Decimal("1.7976931348623157e308"):
        return None
    return number.copy_negate() if accounting else number


def _header_identity(label: str) -> str:
    return workbook_field_label(label.strip())


class NumberCell(BaseModel):
    date: date
    column: int
    value: Decimal
    cell: str | None = None
    formula: str | None = None
    version: int = 0


class NumberEdit(NumberCell):
    sheet: str


class NumberSheet(BaseModel):
    name: str
    headers: list[str]
    cells: list[NumberCell]

    def label(self, column: int) -> str:
        return (
            workbook_field_label(self.headers[column - 1])
            or f"{get_column_letter(column)}列"
        )


def _month_key(day: date) -> str:
    return day.strftime("%Y-%m")


def _monthly_report_period(
    names: set[str], dates: set[date], *, allow_partial: bool = False
) -> str | None:
    """Recognize the monthly ledger layout with its adjacent formula dates."""
    monthly_sheets = SOURCE_CATEGORIES.keys() | {LEGACY_DAILY_USAGE_SHEET}
    if not dates or not monthly_sheets <= names:
        return None
    first_date, last_date = min(dates), max(dates)
    counts = Counter(day.replace(day=1) for day in dates)
    candidates: Counter[date] = Counter()
    for month, count in counts.items():
        last = month.replace(day=monthrange(month.year, month.month)[1])
        if (
            (allow_partial or count == last.day)
            and first_date >= (month - timedelta(days=1)).replace(day=27)
            and last_date <= last + timedelta(days=1)
        ):
            candidates[month] = count
    ranked = candidates.most_common(2)
    if not ranked or (len(ranked) == 2 and ranked[0][1] == ranked[1][1]):
        return None
    return _month_key(ranked[0][0])


def inspect_numbers(
    content: bytes, year: int, start: date | None, end: date | None
) -> dict[str, JsonValue]:
    from app.modules.energy.ledger_imports import (
        in_import_period,
        parse_source_date,
        validate_xlsx_archive,
    )

    validate_xlsx_archive(content)
    books: list[openpyxl.Workbook] = []
    try:
        for cached in (True, False):
            books.append(
                openpyxl.load_workbook(
                    io.BytesIO(content),
                    read_only=True,
                    data_only=cached,
                    keep_links=False,
                )
            )
        if len(books[0].worksheets) > 21:
            raise AppException(413, "单次导入最多包含 21 张工作表")
        names: set[str] = set()
        sheets: list[NumberSheet] = []
        dates: set[date] = set()
        duplicates: dict[str, str] = {}
        skipped: dict[str, Counter[str]] = defaultdict(Counter)
        examples: dict[str, list[str]] = defaultdict(list)
        total = 0
        for values, formulas in zip(
            books[0].worksheets, books[1].worksheets, strict=True
        ):
            name = canonical_sheet(values.title)
            if not name or name in names:
                raise AppException(422, "工作表名称重复或为空")
            names.add(name)
            values.reset_dimensions()
            formulas.reset_dimensions()
            headers: list[str] = []
            days: set[date] = set()
            saw_date = False
            cells: list[NumberCell] = []
            for row_index, (row, original) in enumerate(
                zip(values.iter_rows(), formulas.iter_rows(), strict=True), 1
            ):
                if row_index > 5000 or len(row) > 200:
                    raise AppException(413, "每张工作表最多 5000 行、200 列")
                total += sum(cell.value is not None for cell in original)
                if total > 100_000:
                    raise AppException(413, "工作簿最多保留 100000 个单元格")
                if not row:
                    continue
                day = parse_source_date(row[0].value, year, books[0].epoch)
                if day is None:
                    if not saw_date and row_index <= 2:
                        headers.extend([""] * (len(row) - len(headers)))
                        for index, cell in enumerate(row):
                            if isinstance(cell.value, str) and cell.value.strip():
                                headers[index] = workbook_field_label(cell.value)
                    continue
                saw_date = True
                if not 2000 <= day.year <= 2100 or not in_import_period(
                    day, start, end
                ):
                    continue
                dates.add(day)
                period = _month_key(day)
                before = len(cells)
                for column, (cell, raw) in enumerate(
                    zip(row[1:], original[1:], strict=True), 2
                ):
                    if raw.value is None:
                        continue
                    number = _read_number(cell.value)
                    if number is not None:
                        cells.append(
                            NumberCell(
                                date=day,
                                column=column,
                                value=number,
                                cell=f"{get_column_letter(column)}{row_index}",
                                formula=raw.value
                                if raw.data_type == "f" and isinstance(raw.value, str)
                                else None,
                            )
                        )
                        continue
                    if raw.data_type == "f":
                        reason = "公式没有可读取的数值结果"
                    elif cell.data_type == "e":
                        reason = "Excel 错误值"
                    else:
                        # Text and annotations are outside the numeric ledger.
                        continue
                    skipped[period][reason] += 1
                    if len(examples[period]) < 20:
                        examples[period].append(
                            f"{values.title}!{raw.coordinate} {reason}"
                        )
                if len(cells) > before:
                    if day in days:
                        duplicates.setdefault(
                            period, f"{values.title} 的 {day} 有重复日期，请核对原表"
                        )
                    days.add(day)
            if cells:
                width = max(cell.column for cell in cells)
                headers.extend([""] * (width - len(headers)))
                while len(headers) > width and not headers[-1]:
                    headers.pop()
                sheets.append(
                    NumberSheet(name=values.title, headers=headers, cells=cells)
                )
    except (
        OSError,
        KeyError,
        IndexError,
        ValueError,
        ParseError,
        InvalidFileException,
    ) as exc:
        raise AppException(422, "文件不是有效的 XLSX 工作簿") from exc
    finally:
        for book in books:
            book.close()
    report_period = (
        _monthly_report_period(names, dates, allow_partial=True)
        if start is None and end is None
        else None
    )
    for period, message in duplicates.items():
        if report_period is None or period == report_period:
            raise AppException(422, message)
    if report_period:
        for sheet in sheets:
            sheet.cells = [
                cell for cell in sheet.cells if _month_key(cell.date) == report_period
            ]
        sheets = [sheet for sheet in sheets if sheet.cells]
    periods = Counter(_month_key(cell.date) for sheet in sheets for cell in sheet.cells)
    warning_counts: Counter[str] = Counter()
    warning_examples: list[str] = []
    for period, counts in skipped.items():
        if report_period is None or period == report_period:
            warning_counts.update(counts)
            warning_examples.extend(examples[period])
    if not periods:
        extra = "，请在 Excel 中计算并保存公式结果后重试" if warning_counts else ""
        raise AppException(422, f"所选范围内没有可导入的数值{extra}")
    return {
        "import_mode": NUMBER_IMPORT,
        "year": year,
        "periods": [period for period in sorted(periods)],
        "report_period": report_period,
        "start_date": start.isoformat() if start else None,
        "end_date": end.isoformat() if end else None,
        "sheets": [sheet.model_dump(mode="json") for sheet in sheets],
        "number_count": sum(periods.values()),
        "warnings": [
            *(f"{reason} {count} 项" for reason, count in warning_counts.items()),
            *warning_examples[:20],
        ],
    }


def numeric_sheets(batch: EnergyImportBatch) -> list[NumberSheet]:
    sheets = batch.payload.get("sheets")
    if not isinstance(sheets, list):
        raise AppException(409, "导入批次已失效，请重新预览文件")
    return [NumberSheet.model_validate(sheet) for sheet in sheets]


def _batch_report_period(
    batch: EnergyImportBatch, sheets: list[NumberSheet]
) -> str | None:
    if "report_period" in batch.payload:
        period = batch.payload["report_period"]
        return period if isinstance(period, str) else None
    if batch.payload.get("start_date") or batch.payload.get("end_date"):
        return None
    # Old batches lack explicit ownership. Keep their stricter recognition rule.
    return _monthly_report_period(
        {canonical_sheet(sheet.name) for sheet in sheets},
        {cell.date for sheet in sheets for cell in sheet.cells},
    )


async def number_batches(db: AsyncSession, period: str) -> list[EnergyImportBatch]:
    result = await db.scalars(
        select(EnergyImportBatch)
        .where(
            EnergyImportBatch.is_deleted.is_(False),
            EnergyImportBatch.status == "imported",
            EnergyImportBatch.payload.contains(
                {"import_mode": NUMBER_IMPORT, "periods": [period]}
            ),
        )
        .order_by(EnergyImportBatch.created_at, EnergyImportBatch.id)
        .limit(201)
    )
    batches = list(result.all())
    if len(batches) > 200:
        raise AppException(409, "本月导入批次过多")
    return batches


def sheet_kind(name: str) -> WorkbookDataset:
    canonical = canonical_sheet(name)
    kind = (
        "mixed"
        if canonical == "电量"
        else "reading"
        if canonical in SOURCE_CATEGORIES
        else "usage"
    )
    return WorkbookDataset(name=name, kind=kind)


class NumberMonth:
    def __init__(self, year: int, month: int, batches: list[EnergyImportBatch]) -> None:
        self.batches = {batch.id: batch for batch in batches}
        self.sheet_batches: dict[str, UUID] = {}
        self.year = year
        self.month = month
        self.sheets: dict[str, NumberSheet] = {}
        self.values: dict[tuple[str, date, int], tuple[NumberCell, UUID]] = {}
        self.context_batches: set[UUID] = set()
        self.context_sheets: set[str] = set()
        period = f"{year:04}-{month:02}"
        sources: list[tuple[EnergyImportBatch, list[NumberSheet]]] = []
        for batch in batches:
            sheets = numeric_sheets(batch)
            report_period = _batch_report_period(batch, sheets)
            if report_period and report_period != period:
                self.context_batches.add(batch.id)
            sources.append((batch, sheets))
        # A source for the actual month takes precedence over adjacent-month
        # values. Compatible legacy values can still fill gaps.
        for batch, sheets in sorted(
            sources, key=lambda source: source[0].id in self.context_batches
        ):
            is_context = batch.id in self.context_batches
            for sheet in sheets:
                cells = [
                    cell
                    for cell in sheet.cells
                    if (cell.date.year, cell.date.month) == (year, month)
                ]
                if not cells:
                    continue
                name = canonical_sheet(sheet.name)
                existing = self.sheets.get(name)
                if is_context and existing and name not in self.context_sheets:
                    cells = [
                        cell
                        for cell in cells
                        if cell.column <= len(existing.headers)
                        and _header_identity(sheet.headers[cell.column - 1])
                        == _header_identity(existing.headers[cell.column - 1])
                    ]
                else:
                    if is_context:
                        self.context_sheets.add(name)
                    self.sheet_batches[name] = batch.id
                    if existing is None or len(sheet.headers) > len(existing.headers):
                        self.sheets[name] = sheet
                for cell in cells:
                    self.values.setdefault(
                        (name, cell.date, cell.column), (cell, batch.id)
                    )
        for batch in batches:
            edits = batch.payload.get("number_edits")
            if not isinstance(edits, list):
                continue
            for entry in edits:
                edit = NumberEdit.model_validate(entry)
                if (edit.date.year, edit.date.month) == (year, month):
                    self.values[canonical_sheet(edit.sheet), edit.date, edit.column] = (
                        edit,
                        batch.id,
                    )

    def report(self, dataset: str) -> WorkbookReport | None:
        name = canonical_sheet(dataset)
        sheet = self.sheets.get(name)
        if sheet is None:
            return None
        numeric_columns = {key[2] for key in self.values if key[0] == name}
        value_kind = "reading" if sheet_kind(sheet.name).kind == "reading" else "usage"
        columns = [
            WorkbookColumn(
                key=str(column),
                label=sheet.label(column),
                unit="",
                value_kind=value_kind,
                quantity_kind="",
            )
            for column in range(2, len(sheet.headers) + 1)
            if column in numeric_columns
        ]
        rows: list[WorkbookDay] = []
        available = 0
        for day in range(1, monthrange(self.year, self.month)[1] + 1):
            current = date(self.year, self.month, day)
            cells: dict[str, WorkbookCell] = {}
            for column in columns:
                entry = self.values.get((name, current, int(column.key)))
                if entry is None:
                    cells[column.key] = WorkbookCell(status="source_blank")
                    continue
                cell, batch_id = entry
                cells[column.key] = WorkbookCell(
                    value=cell.value,
                    status="complete",
                    provenance={
                        "source_kind": "manual"
                        if cell.version
                        else "formula"
                        if cell.formula
                        else "excel",
                        **({"formula": cell.formula} if cell.formula else {}),
                        "source_sheet": sheet.name,
                        "version": cell.version,
                        "source_cell": cell.cell,
                        "source_batch_id": str(batch_id),
                    },
                )
                available += 1
            rows.append(WorkbookDay(date=current, cells=cells))
        report = WorkbookReport(
            year=self.year,
            month=self.month,
            dataset=sheet.name,
            columns=columns,
            rows=rows,
            expected_count=len(columns) * len(rows),
            available_count=available,
            numbers_only=True,
        )
        report._source_headers = sheet.headers
        return report

    def has_workshop_calculation(
        self, source: "MonthlySource", dataset: str, column: int, day: date
    ) -> bool:
        sheet = self.sheets.get(dataset)
        return bool(
            sheet
            and 2 <= column <= len(sheet.headers)
            and source.workbook.has_workshop_calculation(
                dataset, column, day, sheet.headers[column - 1]
            )
        )

    def apply_workshop_calculations(
        self, report: WorkbookReport, source: "MonthlySource"
    ) -> None:
        dataset = report.dataset
        sheet = self.sheets[dataset]
        electric = self.sheets.get("电量")
        workbook = source.workbook
        if electric and "电量" in workbook.sheets:
            workbook = workbook.with_electricity_readings(
                (column, day, cell.value, cell.version, electric.headers[column - 1])
                for (name, day, column), (cell, _) in self.values.items()
                if name == "电量"
                and cell.value >= 0
                and 2 <= column <= len(electric.headers)
            )
        columns = {int(column.key): column for column in report.columns}
        for column in range(2, len(sheet.headers) + 1):
            date_rows = [
                row
                for row in report.rows
                if self.has_workshop_calculation(source, dataset, column, row.date)
            ]
            if not date_rows:
                continue
            key = str(column)
            if column not in columns:
                columns[column] = WorkbookColumn(
                    key=key,
                    label=sheet.label(column),
                    unit="",
                    value_kind="usage",
                    quantity_kind="",
                )
                for row in report.rows:
                    row.cells[key] = WorkbookCell(
                        status="source_blank", provenance={"source_kind": "formula"}
                    )
            for row in date_rows:
                result = workbook.report_cell(dataset, column, row.date)
                if result is None:
                    continue
                original = row.cells[key]
                comparison = source_comparison(
                    Calculation(result.calculated_value, result.status, {}), original
                )
                result.provenance["source_batch_id"] = str(source.batch_id)
                if comparison is not None:
                    result.provenance["source_comparison"] = comparison
                row.cells[key] = result
        report.columns = [columns[column] for column in sorted(columns)]
        report.expected_count = len(columns) * len(report.rows)
        report.available_count = sum(
            cell.value is not None and cell.status in {"complete", "adjusted"}
            for row in report.rows
            for cell in row.cells.values()
        )


async def load_number_month(db: AsyncSession, year: int, month: int) -> NumberMonth:
    return NumberMonth(year, month, await number_batches(db, f"{year:04}-{month:02}"))


async def write_number(
    service: "EnergyLedgerService", payload: WorkbookNumberWrite
) -> WorkbookCell:
    await service.repo.serialize_write()
    day = payload.date
    month = await load_number_month(service.db, day.year, day.month)
    name = canonical_sheet(payload.dataset)
    report = month.report(name)
    if report is None:
        raise AppException(404, "对应月份没有导入该工作表")
    if name in WORKSHOP_SHEETS:
        source = await service.monthly_source(day, for_report=True)
        if source and month.has_workshop_calculation(source, name, payload.column, day):
            raise AppException(422, "车间报表计算字段请更正来源数据")
    if not any(column.key == str(payload.column) for column in report.columns):
        raise AppException(422, "该列不属于当前工作表")
    key = name, day, payload.column
    previous = month.values.get(key)
    before = previous[0] if previous else None
    version = before.version if before else 0
    if payload.version != version:
        raise AppException(409, "数值已被修改，请刷新后核对")
    if before and before.value == payload.value:
        return report.rows[day.day - 1].cells[str(payload.column)]
    if before and not payload.reason:
        raise AppException(422, "更正已保存数值必须填写原因")
    batch = month.batches[previous[1] if previous else month.sheet_batches[name]]
    edit = NumberEdit(
        sheet=name,
        date=day,
        column=payload.column,
        value=payload.value,
        cell=before.cell if before else None,
        version=version + 1,
    )
    saved = batch.payload.get("number_edits")
    edits = (
        [
            item
            for item in saved
            if isinstance(item, dict)
            and (item.get("sheet"), item.get("date"), item.get("column"))
            != (name, day.isoformat(), payload.column)
        ]
        if isinstance(saved, list)
        else []
    )
    batch.payload = {
        **batch.payload,
        "number_edits": [*edits, edit.model_dump(mode="json")],
    }
    batch.updated_by = service.actor_id
    service.revision(
        "workbook_number",
        batch,
        edit.version,
        {
            **edit.model_dump(mode="json"),
            "before": str(before.value) if before else None,
        },
        payload.reason,
    )
    await service.db.flush()
    return WorkbookCell(
        value=edit.value,
        status="complete",
        provenance={
            "source_kind": "manual",
            "source_sheet": report.dataset,
            "source_cell": edit.cell,
            "source_batch_id": str(batch.id),
            "version": edit.version,
        },
    )


async def count_new_numbers(db: AsyncSession, batch: EnergyImportBatch) -> int:
    sheets = numeric_sheets(batch)
    periods = batch.payload.get("periods")
    if not isinstance(periods, list) or not periods:
        raise AppException(409, "导入批次已失效，请重新预览文件")
    report_period = _batch_report_period(batch, sheets)
    if report_period and periods != [report_period]:
        raise AppException(409, "月报导入范围已更新，请重新预览文件")
    count = 0
    for period in periods:
        year, month = (int(part) for part in str(period).split("-"))
        previous = await load_number_month(db, year, month)
        owns_month = report_period == period
        for sheet in sheets:
            name = canonical_sheet(sheet.name)
            cells = [
                cell
                for cell in sheet.cells
                if (cell.date.year, cell.date.month) == (year, month)
            ]
            if not cells:
                continue
            existing = previous.sheets.get(name)
            if existing and not (owns_month and name in previous.context_sheets):
                for column, (incoming, stored) in enumerate(
                    zip(sheet.headers, existing.headers, strict=False), 1
                ):
                    if _header_identity(incoming) != _header_identity(stored):
                        letter = get_column_letter(column)
                        raise AppException(
                            409,
                            f"{period} 的 {sheet.name} 已有不同表头，"
                            f"请核对 {letter} 列的名称及顺序",
                        )
            for cell in cells:
                key = (name, cell.date, cell.column)
                recorded = previous.values.get(key)
                if recorded is None or (
                    owns_month
                    and not recorded[0].version
                    and recorded[1] in previous.context_batches
                ):
                    count += 1
                elif recorded[0].value != cell.value:
                    raise AppException(
                        409,
                        f"{sheet.name}!{cell.cell}（{cell.date}）"
                        f"已有不同数值（台账 {recorded[0].value}，"
                        f"Excel {cell.value}），"
                        "整批未导入。请核对原表或通过台账更正。",
                    )
    return count
