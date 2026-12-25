"""Monthly views of the original energy datasets, backed by native facts."""

import asyncio
from calendar import monthrange
from datetime import date
from decimal import Decimal
from typing import Literal

from openpyxl.utils.cell import get_column_letter
from pydantic import BaseModel
from sqlalchemy import select

from app.core.exceptions import AppException
from app.modules.energy.ledger_fields import normalize_label, workbook_field_label
from app.modules.energy.ledger_models import EnergyReading
from app.modules.energy.ledger_numbers import NumberMonth, read_number_month, sheet_kind
from app.modules.energy.ledger_report_headers import report_headers
from app.modules.energy.ledger_schemas import (
    MeterDefinition,
    RuleDefinition,
    UsageReview,
    UsageRow,
    WorkbookCell,
    WorkbookColumn,
    WorkbookDataset,
    WorkbookDay,
    WorkbookReport,
)
from app.modules.energy.ledger_service import EnergyLedgerService
from app.modules.energy.ledger_source_policy import (
    DAILY_USAGE_SHEET,
    SOURCE_CATEGORIES,
    USAGE_SHEETS,
    WORKSHOP_SHEETS,
    manual_input_allowed,
)
from app.modules.energy.ledger_source_workbook import SourceWorkbook, canonical_sheet
from app.modules.energy.ledger_template import stable_code
from app.modules.energy.ledger_workbook_edits import WorkbookEdits

DATASETS = [
    WorkbookDataset(name=name, kind=kind)
    for name, kind in [
        *(
            (name, "mixed" if name == "电量" else "reading")
            for name in SOURCE_CATEGORIES
        ),
        *(
            (name, "usage")
            for name in (*USAGE_SHEETS, DAILY_USAGE_SHEET, *WORKSHOP_SHEETS)
        ),
    ]
]
DATASETS_BY_NAME = {canonical_sheet(dataset.name): dataset for dataset in DATASETS}
# These are the same additive daily-usage columns shown by the dashboard.
DAILY_USAGE_AMOUNT_COLUMNS = frozenset({"2", "3", "4", "6", "7", "8", "9", "10"})


class MonthlyColumnSummary(BaseModel):
    key: str
    label: str
    unit: str
    available_days: int
    expected_days: int
    status: Literal["complete", "partial", "no_data"]
    subtotal: Decimal | None
    latest_value: Decimal | None
    latest_date: date | None


class MonthlyWorkbookSummary(BaseModel):
    year: int
    month: int
    dataset: str
    columns: list[MonthlyColumnSummary]
    total_columns: int
    page: int
    page_size: int


def _summarize_column(
    report: WorkbookReport, column: WorkbookColumn
) -> MonthlyColumnSummary:
    is_daily_usage = canonical_sheet(report.dataset) == canonical_sheet(
        DAILY_USAGE_SHEET
    )
    is_usage = column.value_kind == "usage" or report.dataset == "电量"
    additive = (
        is_usage
        and (
            column.quantity_kind in {"volume", "heat", "mass", "electricity"}
            or report.numbers_only
            or (
                not column.quantity_kind
                and is_daily_usage
                and column.key in DAILY_USAGE_AMOUNT_COLUMNS
            )
        )
        and not any(
            label in column.label for label in ("占比", "比例", "差值", "差额", "排空")
        )
        and (report.numbers_only or column.unit not in {"%", "％", "比例"})
    )
    expected = monthrange(report.year, report.month)[1]
    values: list[tuple[date, Decimal]] = []
    for row in report.rows:
        cell = row.cells.get(column.key)
        if cell is None:
            continue
        if cell.status == "not_applicable" and not is_daily_usage:
            expected -= 1
        if (
            cell.status in {"complete", "adjusted"}
            and cell.value is not None
            and cell.value.is_finite()
            and (report.numbers_only or not is_daily_usage or cell.value >= 0)
        ):
            values.append((row.date, cell.value))

    latest_date, latest_value = values[-1] if values else (None, None)
    return MonthlyColumnSummary(
        key=column.key,
        label=column.label,
        unit=column.unit,
        available_days=len(values),
        expected_days=expected,
        status=(
            "no_data"
            if not values
            else "complete"
            if len(values) == expected
            else "partial"
        ),
        subtotal=(
            sum((value for _, value in values), Decimal(0))
            if additive and values
            else None
        ),
        latest_value=latest_value,
        latest_date=latest_date,
    )


class SnapshotIncompleteError(Exception):
    """A numeric workbook needs additional data from the request session."""


class EnergyWorkbookService:
    def __init__(self, service: EnergyLedgerService | None) -> None:
        self._service = service
        self.number_months: dict[tuple[int, int], NumberMonth] = {}
        self.monthly_edits: dict[tuple[int, int], WorkbookEdits] = {}
        self.facts: dict[tuple[str, date], UsageRow] = {}
        self.readings: dict[tuple[str, date], EnergyReading] = {}
        self.definitions: dict[str, MeterDefinition | RuleDefinition] = {}
        self.headers: dict[str, list[str]] = {}
        self.loaded: tuple[int, int] | None = None
        self.reviews: list[UsageReview] = []
        self.source_workbook: SourceWorkbook | None = None
        self.source_batch_id: str | None = None
        # Database-loaded views track which result fields have been requested.
        # None retains support for a caller supplying a complete preloaded view.
        self._fact_keys: set[str] | None = None

    @property
    def service(self) -> EnergyLedgerService:
        if self._service is None:
            raise SnapshotIncompleteError
        return self._service

    async def monthly_summary(
        self,
        year: int,
        month: int,
        dataset: str,
        *,
        column_key: str | None = None,
        page: int = 1,
        page_size: int = 10,
    ) -> MonthlyWorkbookSummary:
        report = await self.report(year, month, dataset)
        columns = report.columns
        if column_key is not None:
            columns = [column for column in columns if column.key == column_key]
            if not columns:
                raise AppException(404, "该月报中没有指定列")
        offset = (page - 1) * page_size
        return MonthlyWorkbookSummary(
            year=report.year,
            month=report.month,
            dataset=report.dataset,
            columns=[
                _summarize_column(report, column)
                for column in columns[offset : offset + page_size]
            ],
            total_columns=len(columns),
            page=page,
            page_size=page_size,
        )

    async def load(self, year: int, month: int) -> None:
        if self.loaded == (year, month):
            return
        self.facts.clear()
        self.readings.clear()
        self.definitions.clear()
        self.headers.clear()
        self.source_workbook = None
        self.source_batch_id = None
        self.reviews = await self.service.usage_reviews()
        start, end = date(year, month, 1), date(year, month, monthrange(year, month)[1])
        meters = await self.service.meters()
        rules = await self.service.rules()
        for meter in meters:
            self.definitions["point:" + meter.definition.code] = meter.definition
        for rule in rules:
            self.definitions["rule:" + rule.definition.code] = rule.definition
        records = (
            await self.service.db.scalars(
                select(EnergyReading).where(
                    EnergyReading.point_id.in_([meter.id for meter in meters]),
                    EnergyReading.reading_date.between(start, end),
                    EnergyReading.is_deleted.is_(False),
                )
            )
        ).all()
        codes = {meter.id: "point:" + meter.definition.code for meter in meters}
        for reading in records:
            self.readings[(codes[reading.point_id], reading.reading_date)] = reading
        selected = await self.service.monthly_source(start, for_report=True)
        if selected is not None:
            self.source_workbook = selected.workbook
            self.source_batch_id = str(selected.batch_id)
            self.headers = {
                name: sheet.headers for name, sheet in selected.workbook.sheets.items()
            }
        self._fact_keys = set()
        self.loaded = (year, month)

    def matches(
        self,
        key: str,
        definition: MeterDefinition | RuleDefinition,
        sheet: str,
        column: int,
    ) -> bool:
        if self.source_workbook is not None and definition.source_sheet:
            binding = self.source_workbook.field_for(definition)
            return bool(
                binding is not None
                and canonical_sheet(str(binding["source_sheet"]))
                == canonical_sheet(sheet)
                and binding["source_column"] == column
            )
        if definition.source_sheet:
            return (
                canonical_sheet(definition.source_sheet) == canonical_sheet(sheet)
                and definition.source_column == column
            )
        # Compatibility with older extracted configurations.
        code = key.split(":", 1)[1]
        original = stable_code(sheet, column)
        return code == original or code.endswith("_" + original)

    async def number_month(self, year: int, month: int) -> NumberMonth:
        key = year, month
        if key not in self.number_months:
            self.number_months[key] = await read_number_month(
                self.service.db, year, month
            )
        return self.number_months[key]

    async def datasets(self, year: int, month: int) -> list[WorkbookDataset]:
        edits = await self.edits(year, month)
        return edits.datasets(await self.base_datasets(year, month))

    async def base_datasets(self, year: int, month: int) -> list[WorkbookDataset]:
        numbers = await self.number_month(year, month)
        return [
            *DATASETS,
            *(
                sheet_kind(sheet.name)
                for key, sheet in numbers.sheets.items()
                if key not in DATASETS_BY_NAME
            ),
        ]

    async def reserved_datasets(self, year: int, month: int) -> list[WorkbookDataset]:
        return await self.base_datasets(year, month)

    async def edits(self, year: int, month: int) -> WorkbookEdits:
        key = year, month
        if key not in self.monthly_edits:
            edits = WorkbookEdits(self, year, month)
            await edits.load()
            self.monthly_edits[key] = edits
        return self.monthly_edits[key]

    async def report(self, year: int, month: int, dataset: str) -> WorkbookReport:
        with self.service.workbook_inputs():
            return await (await self.edits(year, month)).report(dataset)

    async def base_report(self, year: int, month: int, dataset: str) -> WorkbookReport:
        numbers = await self.number_month(year, month)
        numeric_report = numbers.report(dataset)
        if numeric_report is not None:
            # Monthly Excel reports already contain the workshop results.
            # Only standalone readings need the archived calculation model.
            if (
                numeric_report.dataset in WORKSHOP_SHEETS
                and not numbers.has_monthly_import
            ):
                source = await self.service.monthly_source(
                    date(year, month, 1), for_report=True
                )
                if source is not None:
                    numbers.apply_workshop_calculations(numeric_report, source)
            return numeric_report
        dataset_key = canonical_sheet(dataset)
        dataset_definition = DATASETS_BY_NAME.get(dataset_key)
        if dataset_definition is None:
            raise AppException(404, "能源数据表不存在")
        await self.load(year, month)
        source_name = (
            self.source_workbook.resolve_sheet(dataset)
            if self.source_workbook
            else dataset
        )
        headers = self.headers.get(source_name, [])
        defaults = report_headers(dataset)
        kind = dataset_definition.kind
        source_fields = (
            {
                field["source_column"]: field
                for field in self.source_workbook.field_mappings
                if field["source_sheet"] == source_name
            }
            if self.source_workbook
            else {}
        )
        last_column = max(
            [len(headers), len(defaults), 200 if not headers else 0]
            + [
                definition.source_column or 0
                for definition in self.definitions.values()
                if canonical_sheet(definition.source_sheet) == dataset_key
            ]
        )
        columns: list[WorkbookColumn] = []
        candidates: dict[str, list[str]] = {}
        # Bind each definition once. Explicit bindings take precedence, while
        # preserving duplicate candidates and their original order.
        explicit: dict[int, list[str]] = {}
        legacy: dict[str, list[str]] = {}
        for key, candidate in self.definitions.items():
            if not candidate.source_sheet:
                code = key.split(":", 1)[1]
                suffix = code[code.rfind("xlsx_"):] if "xlsx_" in code else ""
                if suffix and (code == suffix or code.endswith("_" + suffix)):
                    legacy.setdefault(suffix, []).append(key)
                continue
            if self.source_workbook is not None:
                mapped_field = self.source_workbook.field_for(candidate)
                if (
                    mapped_field is None
                    or canonical_sheet(str(mapped_field["source_sheet"])) != dataset_key
                ):
                    continue
                position = mapped_field["source_column"]
            else:
                if canonical_sheet(candidate.source_sheet) != dataset_key:
                    continue
                position = candidate.source_column
            if isinstance(position, int):
                explicit.setdefault(position, []).append(key)
        for column in range(2, last_column + 1):
            keys = explicit.get(column) or legacy.get(stable_code(dataset, column), [])
            label = headers[column - 1].strip() if column <= len(headers) else ""
            if not label and keys:
                label = self.definitions[keys[0]].name
            binding = source_fields.get(column)
            if binding is not None and binding["kind"] == "excluded":
                continue
            if not label and binding is not None and binding["kind"] == "calculated":
                label = str(binding["business_name"])
            if not label and column <= len(defaults):
                label = defaults[column - 1] or f"{get_column_letter(column)}列"
            if not label:
                continue
            definition = next(
                (
                    self.definitions[key]
                    for key in keys
                    if self.definitions[key].enabled
                ),
                self.definitions[keys[0]] if keys else None,
            )
            col_key = str(column)
            candidates[col_key] = keys
            columns.append(
                WorkbookColumn(
                    key=col_key,
                    label=label,
                    unit=definition.unit if definition else "",
                    value_kind="reading"
                    if kind == "reading"
                    or (binding is not None and binding["kind"] == "reading")
                    or (keys and all(key.startswith("point:") for key in keys))
                    else "usage",
                    quantity_kind=definition.quantity_kind if definition else "",
                )
            )
        if self._fact_keys is not None:
            requested = {
                key
                for keys in candidates.values()
                for key in keys
                if key.startswith("rule:")
            }
            if self.source_workbook and all(
                self.source_workbook.calculates_on(date(year, month, day))
                for day in range(1, monthrange(year, month)[1] + 1)
            ):
                requested.clear()
            missing = requested - self._fact_keys
            if missing:
                report = await self.service.report(
                    date(year, month, 1),
                    date(year, month, monthrange(year, month)[1]),
                    report_scope="all",
                    include_all=True,
                    metric_keys=missing,
                    include_entry_counts=False,
                )
                self.facts.update(
                    ((row.metric_key, row.usage_date), row) for row in report.rows
                )
                self._fact_keys.update(missing)
        reviews_by_column: dict[str, list[UsageReview]] = {}
        for review in self.reviews:
            if canonical_sheet(review.dataset) == dataset_key:
                reviews_by_column.setdefault(str(review.column), []).append(review)
        rows: list[WorkbookDay] = []
        expected, available = 0, 0
        last_day = monthrange(year, month)[1]
        for day in range(1, last_day + 1):
            # Keep long formula runs interruptible without sharing session state.
            if day > 1 and self.source_workbook is not None:
                await asyncio.sleep(0)
            current = date(year, month, day)
            cells: dict[str, WorkbookCell] = {}
            for field in columns:
                if self.source_workbook is not None and field.value_kind == "usage":
                    binding = source_fields.get(int(field.key))
                    source_cell = (
                        self.source_workbook.report_cell(
                            source_name, int(field.key), current
                        )
                        if binding is not None
                        else None
                    )
                    if source_cell is not None:
                        source_cell.provenance["source_batch_id"] = self.source_batch_id
                        cells[field.key] = source_cell
                        expected += source_cell.status != "not_applicable"
                        available += (
                            source_cell.value is not None
                            and source_cell.status in {"complete", "adjusted"}
                        )
                        continue
                choices: list[WorkbookCell] = []
                for key in candidates[field.key]:
                    definition = self.definitions[key]
                    if key.startswith("point:"):
                        if isinstance(
                            definition, MeterDefinition
                        ) and not manual_input_allowed(
                            definition.source_sheet,
                            definition.name,
                            definition.reading_type,
                            definition.category,
                        ):
                            if definition.enabled:
                                choices.append(
                                    WorkbookCell(status="configuration_conflict")
                                )
                            continue
                        reading = self.readings.get((key, current))
                        if reading and reading.value is not None:
                            choices.append(
                                WorkbookCell(
                                    value=reading.value,
                                    status="complete",
                                    reading_id=reading.id,
                                    provenance={
                                        "source_kind": "reading",
                                        "source": reading.source,
                                        "version": reading.version,
                                        "reading_date": str(current),
                                    },
                                )
                            )
                        elif (
                            definition.enabled
                            and definition.active_from <= current
                            and (
                                definition.active_to is None
                                or current <= definition.active_to
                            )
                        ):
                            if (
                                definition.frequency != "monthly"
                                or day == last_day
                            ):
                                choices.append(WorkbookCell(status="missing_reading"))
                    elif fact := self.facts.get((key, current)):
                        choices.append(
                            WorkbookCell(
                                value=fact.calculated_value
                                if fact.status == "negative_usage"
                                else fact.effective_value,
                                calculated_value=fact.calculated_value,
                                status=fact.status,
                                trace_id=None
                                if fact.provenance.get("unmaterialized")
                                else fact.id,
                                provenance=fact.provenance,
                            )
                        )
                if len(choices) > 1:
                    cell = WorkbookCell(status="configuration_conflict")
                elif choices:
                    cell = choices[0]
                else:
                    cell = WorkbookCell(
                        status="unconfigured"
                        if not candidates[field.key]
                        or not any(
                            self.definitions[key].enabled
                            for key in candidates[field.key]
                        )
                        else "not_applicable"
                    )
                if field.value_kind == "usage":
                    evidence = [
                        item
                        for review in reviews_by_column.get(field.key, ())
                        for item in review.evidence_on(current)
                    ]
                    if evidence:
                        cell = cell.model_copy(
                            update={
                                "value": None,
                                "status": "pending_review",
                                "provenance": {**cell.provenance, "review": evidence},
                            }
                        )
                cells[field.key] = cell
                expected += cell.status != "not_applicable"
                available += cell.value is not None and cell.status in {
                    "complete",
                    "adjusted",
                }
            rows.append(WorkbookDay(date=current, cells=cells))
        # A configured meter or rule alone does not constitute a monthly
        # submission. Preserve real readings, reviews and calculation errors.
        if (
            not headers
            and not self.readings
            and all(
                cell.status
                in {
                    "missing_reading",
                    "missing_dependency",
                    "unconfigured",
                    "not_applicable",
                }
                and cell.value is None
                and cell.calculated_value is None
                for row in rows
                for cell in row.cells.values()
            )
        ):
            for field in columns:
                index = int(field.key) - 1
                label = workbook_field_label(field.label.rsplit("·", 1)[-1])
                if index < len(defaults) and normalize_label(label) == normalize_label(
                    defaults[index]
                ):
                    field.label = defaults[index]
            for row in rows:
                row.cells = {
                    field.key: WorkbookCell(status="source_blank") for field in columns
                }
            expected = len(rows) * len(columns)
        workbook_report = WorkbookReport(
            year=year,
            month=month,
            dataset=dataset,
            columns=columns,
            rows=rows,
            expected_count=expected,
            available_count=available,
        )
        # Only unbound templates may use workbook cells in place of ledger readings.
        if (
            dataset in SOURCE_CATEGORIES
            and not headers
            and not any(candidates.values())
        ):
            workbook_report._template_headers = defaults
        return workbook_report
