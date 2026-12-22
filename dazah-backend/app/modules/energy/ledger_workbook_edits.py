"""Monthly worksheet structure, cell overrides and spreadsheet calculation."""

import re
from calendar import monthrange
from datetime import date
from decimal import Decimal, localcontext
from hashlib import blake2b
from typing import TYPE_CHECKING
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from openpyxl.utils.cell import column_index_from_string, get_column_letter
from pydantic import BaseModel, Field, JsonValue
from sqlalchemy import select

from app.core.exceptions import AppException
from app.modules.energy.ledger_fields import workbook_field_label
from app.modules.energy.ledger_models import EnergyWorkbookEdit
from app.modules.energy.ledger_schemas import (
    DirectReadingItem,
    DirectReadingValue,
    WorkbookCell,
    WorkbookCellEdit,
    WorkbookColumn,
    WorkbookCreate,
    WorkbookDataset,
    WorkbookDay,
    WorkbookEdit,
    WorkbookFieldEdit,
    WorkbookInput,
    WorkbookReport,
)
from app.modules.energy.ledger_source_policy import (
    SOURCE_CATEGORIES,
    input_column_allowed,
)
from app.modules.energy.ledger_source_workbook import (
    ADDRESS,
    GRID_REFERENCE,
    SourceFormulaError,
    SourceWorkbook,
    canonical_sheet,
)

if TYPE_CHECKING:
    from app.modules.energy.ledger_workbook import EnergyWorkbookService

MAX_CUSTOM_SHEETS = 30
MAX_PERIOD_INPUT_CHARS = 400_000


def sheet_key(name: str) -> str:
    return canonical_sheet(name).casefold()


def address(day: int, column: int) -> str:
    return f"{get_column_letter(column)}{day + 1}"


def workbook_error(status: int, code: str, message: str) -> AppException:
    return AppException(status, message, {"error_code": f"ENERGY_WORKBOOK_{code}"})


class WorksheetDefinition(BaseModel):
    name: str
    custom: bool = False
    fields: dict[str, WorkbookFieldEdit] = Field(default_factory=dict)
    cells: dict[str, WorkbookInput] = Field(default_factory=dict)
    versions: dict[str, int] = Field(default_factory=dict)


class MonthlyGrid(SourceWorkbook):
    def __init__(
        self,
        reports: dict[str, WorkbookReport],
        definitions: dict[str, WorksheetDefinition],
    ) -> None:
        super().__init__({})
        self.reports = reports
        self.definitions = definitions
        self.days = {
            key: {row.date.day + 1: row for row in report.rows}
            for key, report in reports.items()
        }
        self.columns = {
            key: {column.key for column in report.columns}
            for key, report in reports.items()
        }

    def resolve_sheet(self, name: str) -> str:
        return sheet_key(name)

    def result(
        self, sheet: str, address: str, stack: tuple[tuple[str, str], ...] = ()
    ) -> WorkbookCell:
        key = sheet_key(sheet), address
        if key in stack or len(stack) >= 64:
            return WorkbookCell(status="source_formula_cycle")
        if key in self._cache:
            return self._cache[key]
        parts = ADDRESS.fullmatch(address)
        if parts is None or key[0] not in self.reports:
            return WorkbookCell(
                status="source_missing_sheet" if parts else "source_formula_error"
            )
        column, row_number = str(column_index_from_string(parts[1])), int(parts[2])
        row = self.days[key[0]].get(row_number)
        if row_number > 5000 or int(column) > 200:
            return WorkbookCell(status="workbook_invalid_reference")
        if row_number == 1:
            return WorkbookCell(status="source_non_numeric")
        if row is None or column not in self.columns[key[0]]:
            if row is not None and column == "1":
                return WorkbookCell(
                    status="complete",
                    value=Decimal((row.date - date(1899, 12, 30)).days),
                )
            return WorkbookCell(status="source_blank")
        definition = self.definitions.get(key[0])
        entry = definition.cells.get(address) if definition else None
        if entry is None:
            cell = row.cells.get(column, WorkbookCell(status="source_blank"))
            if cell.status not in {"source_blank", "complete", "adjusted"}:
                return cell.model_copy(update={"value": None})
            return cell
        provenance: dict[str, JsonValue] = {
            "source_kind": "formula" if entry.kind == "formula" else "workbook_edit",
            "source_sheet": self.reports[key[0]].dataset,
            "source_cell": address,
        }
        cell = WorkbookCell(
            status="source_blank", edit_input=entry, provenance=provenance
        )
        if entry.kind == "text":
            cell.status = "complete"
        elif entry.kind == "number":
            cell.value = Decimal(entry.content)
            cell.status = "complete"
        elif entry.kind == "formula":
            evidence: list[JsonValue] = []
            cell.provenance.update(formula=entry.content, sources=evidence)
            try:
                value = self._formula(
                    key[0], entry.content, stack + (key,), evidence, None, grid=True
                )
                if not value.is_finite() or abs(value) >= Decimal("1e20"):
                    raise SourceFormulaError("out_of_range")
                with localcontext() as context:
                    context.prec = 60
                    cell.value = cell.calculated_value = value.quantize(
                        Decimal(".00000001")
                    )
                self._values[key] = value
                cell.status = "complete"
            except SourceFormulaError as exc:
                cell.status = exc.status
            except (ArithmeticError, SyntaxError, RecursionError, ValueError):
                cell.status = "source_formula_error"
        self._cache[key] = cell
        return cell


class WorkbookEdits:
    def __init__(
        self, workbook: "EnergyWorkbookService", year: int, month: int
    ) -> None:
        self.workbook = workbook
        self.service = workbook.service
        self.period = date(year, month, 1)
        self.length = monthrange(year, month)[1]
        self.records: dict[str, EnergyWorkbookEdit] = {}
        self.definitions: dict[str, WorksheetDefinition] = {}

    async def load(self) -> None:
        rows = await self.service.db.scalars(
            select(EnergyWorkbookEdit)
            .where(
                EnergyWorkbookEdit.period == self.period,
                EnergyWorkbookEdit.is_deleted.is_(False),
            )
            .execution_options(populate_existing=True)
        )
        self.records = {row.dataset: row for row in rows.all()}
        self.definitions = {
            key: WorksheetDefinition.model_validate(row.definition)
            for key, row in self.records.items()
        }

    def datasets(self, base: list[WorkbookDataset]) -> list[WorkbookDataset]:
        sheets = {sheet_key(item.name): item for item in base}
        for key, item in sorted(
            self.definitions.items(), key=lambda entry: entry[1].name
        ):
            configured = self.feishu_configured(key)
            if not item.custom and key in sheets:
                sheets[key] = sheets[key].model_copy(
                    update={"feishu_configured": configured}
                )
            else:
                sheets[key] = WorkbookDataset(
                    name=item.name,
                    kind="mixed",
                    custom=item.custom,
                    feishu_configured=configured,
                )
        return list(sheets.values())

    def feishu_configured(self, key: str) -> bool:
        definition = self.definitions.get(key)
        return bool(
            definition
            and any(field.feishu_input for field in definition.fields.values())
        )

    def uses_card_cells(self, report: WorkbookReport) -> bool:
        return bool(
            report.custom
            or report._template_headers
            or self.feishu_configured(sheet_key(report.dataset))
            or (report.numbers_only and report.dataset in SOURCE_CATEGORIES)
        )

    def feishu_columns(self, report: WorkbookReport) -> list[WorkbookColumn]:
        if report.custom or self.feishu_configured(sheet_key(report.dataset)):
            return [column for column in report.columns if column.feishu_input]
        if report._template_headers:
            defaults: list[JsonValue] = list(report._template_headers)
            return [
                column
                for column in report.columns
                if input_column_allowed(
                    report.dataset, defaults, int(column.key), set()
                )
            ]
        if not report.numbers_only:
            return []
        # Template-only columns are visible in the report but do not create
        # implicit Feishu assignments.
        imported: set[str] = set()
        computed: set[int] = set()
        for row in report.rows:
            for key, cell in row.cells.items():
                if cell.provenance.get("source_batch_id"):
                    imported.add(key)
                if cell.provenance.get("source_kind") == "formula":
                    computed.add(int(key))
        headers: list[JsonValue] = list(report._source_headers)
        return [
            column
            for column in report.columns
            if column.key in imported
            and input_column_allowed(report.dataset, headers, int(column.key), computed)
        ]

    async def card_fields(
        self, name: str, day: date, *, report: WorkbookReport | None = None
    ) -> dict[UUID, tuple[int, DirectReadingItem]] | None:
        key = sheet_key(name)
        if key not in self.records and name not in SOURCE_CATEGORIES:
            return None
        report = report if report is not None else await self.report(name)
        if not self.uses_card_cells(report):
            return None
        definition = self.definitions.get(key)
        versions = definition.versions if definition else {}
        namespace = (
            self.records[key].id
            if report.custom or self.feishu_configured(key)
            else uuid5(NAMESPACE_URL, f"dazah:energy-card-cells:{self.period}:{key}")
        )
        row = report.rows[day.day - 1]
        fields: dict[UUID, tuple[int, DirectReadingItem]] = {}
        for column in self.feishu_columns(report):
            cell = row.cells[column.key]
            if (
                cell.status not in {"source_blank", "missing_reading", "unconfigured"}
                or cell.provenance.get("source_kind") == "formula"
            ):
                continue
            point_id = uuid5(namespace, column.key)
            position = address(day.day, int(column.key))
            field = definition.fields.get(column.key) if definition else None
            # Bind a card to the field definition and the target cell, allowing
            # multiple parts of one card to fill different columns independently.
            fingerprint = blake2b(
                repr(
                    (
                        field.label if field else column.label,
                        column.unit,
                        versions.get(column.key),
                        versions.get(position),
                        cell.edit_input,
                    )
                ).encode(),
                digest_size=6,
            )
            fields[point_id] = (
                int(column.key),
                DirectReadingItem(
                    point_id=point_id,
                    name=column.label,
                    unit=column.unit,
                    precision=8,
                    version=int.from_bytes(fingerprint.digest()),
                ),
            )
        return fields

    async def apply_card(
        self, name: str, day: date, values: list[DirectReadingValue]
    ) -> None:
        await self.service.repo.serialize_write()
        await self.load()
        fields = await self.card_fields(name, day) or {}
        changes = []
        for value in values:
            target = fields.get(value.point_id)
            if target is None or target[1].version != value.version:
                raise workbook_error(
                    409, "STALE", "报表字段或数据已变更，请重新发送填报卡片"
                )
            changes.append(
                WorkbookCellEdit(
                    day=day.day,
                    column=target[0],
                    input=WorkbookInput(
                        kind="number", content=format(value.value, "f")
                    ),
                )
            )
        record = self.records.get(sheet_key(name))
        await self.save(
            WorkbookEdit(
                year=day.year,
                month=day.month,
                dataset=name,
                version=record.version if record else 0,
                cells=changes,
                reason="通过飞书填报卡片录入",
            ),
            source="feishu",
        )

    async def shape(self, name: str) -> WorkbookReport:
        key = sheet_key(name)
        definition = self.definitions.get(key)
        if definition and definition.custom:
            report = WorkbookReport(
                year=self.period.year,
                month=self.period.month,
                dataset=definition.name,
                columns=[],
                rows=[
                    WorkbookDay(date=self.period.replace(day=day), cells={})
                    for day in range(1, self.length + 1)
                ],
                available_count=0,
                expected_count=0,
                custom=True,
            )
        else:
            report = await self.workbook.base_report(
                self.period.year, self.period.month, name
            )
        columns = {column.key: column for column in report.columns}
        for key, field in definition.fields.items() if definition else ():
            original = columns.get(key) or WorkbookColumn(
                key=key,
                label=field.label,
                unit=field.unit,
                value_kind="usage",
                quantity_kind="",
            )
            columns[key] = original.model_copy(
                update={
                    "label": field.label,
                    "unit": field.unit,
                    "feishu_input": field.feishu_input,
                }
            )
        report.columns = sorted(columns.values(), key=lambda field: int(field.key))
        for column in report.columns:
            column.label = workbook_field_label(column.label) or (
                f"{get_column_letter(int(column.key))}列"
            )
        for row in report.rows:
            for key in columns.keys() - row.cells.keys():
                row.cells[key] = WorkbookCell(status="source_blank")
        return report

    async def report(self, name: str) -> WorkbookReport:
        key = sheet_key(name)
        report = await self.shape(name)
        if key not in self.records:
            return report
        names = {
            sheet_key(item.name): item.name
            for item in await self.workbook.reserved_datasets(
                self.period.year, self.period.month
            )
        }
        names.update({key: item.name for key, item in self.definitions.items()})
        reports = {key: report}
        visited: set[str] = set()
        pending = [key]
        while pending:
            current = pending.pop()
            if current in visited:
                continue
            visited.add(current)
            definition = self.definitions.get(current)
            if definition is None:
                continue
            for entry in definition.cells.values():
                if entry.kind != "formula":
                    continue
                for match in GRID_REFERENCE.finditer(entry.content):
                    token = match["sheet"]
                    if token:
                        lookup = sheet_key(
                            token[1:-1].replace("''", "'")
                            if token.startswith("'")
                            else token
                        )
                        if lookup in names and lookup not in reports:
                            reports[lookup] = await self.shape(names[lookup])
                            pending.append(lookup)
        grid = MonthlyGrid(reports, self.definitions)
        definition = self.definitions[key]
        report.edit_version = self.records[key].version
        for row in report.rows:
            for column in report.columns:
                position = address(row.date.day, int(column.key))
                if position in definition.cells:
                    row.cells[column.key] = grid.result(key, position)
        report.expected_count = sum(
            cell.status != "not_applicable"
            for row in report.rows
            for cell in row.cells.values()
        )
        report.available_count = sum(
            cell.status in {"complete", "adjusted"}
            and (
                cell.value is not None
                or (cell.edit_input is not None and cell.edit_input.kind == "text")
            )
            for row in report.rows
            for cell in row.cells.values()
        )
        return report

    async def create(self, payload: WorkbookCreate) -> WorkbookDataset:
        await self.service.repo.serialize_write()
        await self.load()
        name = payload.name
        if (
            re.search(r"[\[\]:*?/\\\x00-\x1f]", name)
            or name.startswith("'")
            or name.endswith("'")
        ):
            raise workbook_error(
                422, "NAME", "报表名称包含 Excel 工作表名称不允许的字符"
            )
        names = await self.workbook.reserved_datasets(payload.year, payload.month)
        key = sheet_key(name)
        if key in self.records or any(sheet_key(item.name) == key for item in names):
            raise workbook_error(409, "NAME_EXISTS", "本月已有同名报表")
        if sum(item.custom for item in self.definitions.values()) >= MAX_CUSTOM_SHEETS:
            raise workbook_error(409, "LIMIT", "本月已达到自定义报表数量上限")
        record = self.new_record(key)
        record.version = 1
        record.definition = WorksheetDefinition(name=name, custom=True).model_dump(
            mode="json"
        )
        self.service.revision(
            "workbook_edit",
            record,
            1,
            {"name": name, "period": str(self.period)},
            "新增报表",
        )
        await self.service.db.flush()
        return WorkbookDataset(name=name, kind="mixed", custom=True)

    def new_record(self, key: str) -> EnergyWorkbookEdit:
        record = EnergyWorkbookEdit(
            id=uuid4(),
            period=self.period,
            dataset=key,
            version=0,
            definition={},
            created_by=self.service.actor_id,
        )
        self.service.db.add(record)
        return record

    async def save(
        self, payload: WorkbookEdit, *, source: str = "platform"
    ) -> WorkbookReport:
        await self.service.repo.serialize_write()
        await self.load()
        key = sheet_key(payload.dataset)
        version = self.records[key].version if key in self.records else 0
        if payload.version != version:
            raise workbook_error(409, "STALE", "报表已被修改，请核对最新内容后再提交")
        report = await self.shape(payload.dataset)
        current = self.definitions.get(key, WorksheetDefinition(name=report.dataset))
        definition = current.model_copy(deep=True)
        columns = {int(column.key) for column in report.columns}
        for field in payload.fields:
            if field.create == (field.column in columns):
                raise workbook_error(409, "FIELD", "字段位置已变更，请刷新报表")
            label = workbook_field_label(field.label)
            if not label:
                raise workbook_error(422, "FIELD", "请输入原始字段名称")
            field = field.model_copy(update={"label": label})
            definition.fields[str(field.column)] = field
            if field != current.fields.get(str(field.column)):
                definition.versions[str(field.column)] = version + 1
            columns.add(field.column)
        for edit in payload.cells:
            if edit.day > self.length or edit.column not in columns:
                raise workbook_error(422, "CELL", "单元格超出本月日期或字段范围")
            position = address(edit.day, edit.column)
            if edit.input is None:
                definition.cells.pop(position, None)
            else:
                definition.cells[position] = edit.input
            if edit.input != current.cells.get(position):
                definition.versions[position] = version + 1
        if definition == current:
            return await self.report(payload.dataset)
        if (
            sum(
                len(entry.content)
                for item in [
                    definition,
                    *(item for name, item in self.definitions.items() if name != key),
                ]
                for entry in item.cells.values()
            )
            > MAX_PERIOD_INPUT_CHARS
        ):
            raise workbook_error(409, "LIMIT", "本月报表编辑内容已达到容量上限")
        record = self.records.get(key) or self.new_record(key)
        record.version = version + 1
        record.updated_by = self.service.actor_id
        record.definition = definition.model_dump(mode="json")
        self.service.revision(
            "workbook_edit",
            record,
            record.version,
            {
                "period": str(self.period),
                "name": report.dataset,
                "source": source,
                "before_fields": {
                    str(field.column): current.fields[str(field.column)].model_dump(
                        mode="json"
                    )
                    if str(field.column) in current.fields
                    else None
                    for field in payload.fields
                },
                "before_cells": {
                    position: current.cells[position].model_dump(mode="json")
                    if position in current.cells
                    else None
                    for edit in payload.cells
                    if (position := address(edit.day, edit.column))
                },
                "changes": payload.model_dump(mode="json"),
            },
            payload.reason,
        )
        await self.service.db.flush()
        self.records[key] = record
        self.definitions[key] = definition
        return await self.report(payload.dataset)
