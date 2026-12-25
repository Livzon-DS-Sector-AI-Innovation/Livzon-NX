"""Monthly worksheet structure, cell overrides and spreadsheet calculation."""

import asyncio
import re
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal, localcontext
from hashlib import blake2b
from typing import TYPE_CHECKING
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from openpyxl.utils.cell import column_index_from_string, get_column_letter
from pydantic import BaseModel, Field, JsonValue
from sqlalchemy import select

from app.core.exceptions import AppException
from app.modules.energy.ledger_default_formulas import add_defaults, standard_layout
from app.modules.energy.ledger_fields import workbook_field_label
from app.modules.energy.ledger_formula_links import (
    FormulaLinks,
    LinkedFormula,
    Position,
    address,
)
from app.modules.energy.ledger_formula_links import (
    sheet_key as sheet_key,
)
from app.modules.energy.ledger_models import EnergyWorkbookEdit
from app.modules.energy.ledger_schemas import (
    DirectReadingItem,
    DirectReadingValue,
    WorkbookCell,
    WorkbookCellEdit,
    WorkbookChange,
    WorkbookColumn,
    WorkbookCreate,
    WorkbookDataset,
    WorkbookDay,
    WorkbookEdit,
    WorkbookFieldEdit,
    WorkbookHistory,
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
from app.platform.identity.public_api import user_display_names

if TYPE_CHECKING:
    from app.modules.energy.ledger_service import EnergyLedgerService
    from app.modules.energy.ledger_workbook import EnergyWorkbookService

MAX_CUSTOM_SHEETS = 30
MAX_PERIOD_INPUT_CHARS = 400_000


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
        links: dict[Position, LinkedFormula] | None = None,
    ) -> None:
        super().__init__({})
        self.links = links or {}
        self.boundary: dict[Position, WorkbookCell] = {}
        self.standard = {n for n, report in reports.items() if standard_layout(report)}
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

    def affected_by_edit(self, key: Position, changed: set[Position]) -> bool:
        """Keep unrelated saved totals on partial imports without masking clears."""
        if not changed:
            return False
        pending = [key]
        seen = set()
        while pending:
            current = pending.pop()
            if current in changed:
                return True
            if current in seen:
                continue
            seen.add(current)
            link = self.links.get(current)
            if not link:
                continue
            if not link.template:
                return True  # imported links here are already affected
            for match in GRID_REFERENCE.finditer(link.original):
                source = match["sheet"] or current[0]
                pending.append((source, match["column"] + match["row"]))
            if current[0] == "电量" and current[1].startswith("AO"):
                pending.extend(
                    ("电量", f"{get_column_letter(i)}{current[1][2:]}")
                    for i in range(3, 40)
                )
        return False

    def resolve_sheet(self, name: str) -> str:
        return sheet_key(name)

    def result(
        self, sheet: str, address: str, stack: tuple[tuple[str, str], ...] = ()
    ) -> WorkbookCell:
        key = sheet_key(sheet), address
        if key in stack or len(stack) >= 64:
            return WorkbookCell(status="source_formula_cycle")
        parent = self.links.get(stack[-1]) if stack else None
        if parent and parent.template:
            if key[0] not in self.standard:
                return WorkbookCell(status="missing_dependency")
            if key in self.boundary:
                return self.boundary[key]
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
        linked = self.links.get(key) if entry is None else None
        if linked is not None:
            original = row.cells[column]
            if original.provenance.get("review") or original.status in {
                "source_formula_error",
                "source_date_conflict",
                "configuration_conflict",
            }:
                return original
            cell = WorkbookCell(
                status="missing_dependency",
                provenance={
                    **original.provenance,
                    "source_kind": "formula",
                    "source_cell": linked.source_cell,
                    "formula": linked.original,
                },
            )
            if linked.template:
                cell.provenance["template"] = "october"
                if original.value is not None:
                    cell.provenance["imported_value"] = str(original.value)
            if linked.expression:
                self.calculate(cell, key, linked.expression, stack)
            if linked.template and cell.status in {
                "missing_dependency",
                "unconfigured",
                "missing_reading",
            }:
                cell.status = "source_blank"
            self._cache[key] = cell
            return cell
        if entry is None:
            existing = row.cells.get(column)
            if existing is None:
                return WorkbookCell(status="source_blank")
            if existing.status not in {"source_blank", "complete", "adjusted"}:
                return existing.model_copy(update={"value": None})
            return existing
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
            cell.provenance["formula"] = entry.content
            self.calculate(cell, key, entry.content, stack)
        self._cache[key] = cell
        return cell

    def calculate(
        self,
        cell: WorkbookCell,
        key: Position,
        expression: str,
        stack: tuple[Position, ...],
    ) -> None:
        evidence: list[JsonValue] = []
        cell.provenance.update(sources=evidence)
        try:
            value = self._formula(
                key[0],
                expression,
                stack + (key,),
                evidence,
                None,
                grid=True,
                linked=key in self.links,
                template=bool(cell.provenance.get("template")),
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


class WorkbookEdits:
    def __init__(
        self, workbook: "EnergyWorkbookService", year: int, month: int
    ) -> None:
        self.workbook = workbook
        self.period = date(year, month, 1)
        self.length = monthrange(year, month)[1]
        self.records: dict[str, EnergyWorkbookEdit] = {}
        self.definitions: dict[str, WorksheetDefinition] = {}
        self._links: dict[Position, LinkedFormula] | None = None
        self._linked_source: SourceWorkbook | None = None
        self._next: EnergyWorkbookService | None = None
        self._changed: set[Position] = set()

    @property
    def service(self) -> "EnergyLedgerService":
        return self.workbook.service

    async def load(self) -> None:
        self._links = None
        self._next = None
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

    async def history(self, name: str, day: date, column: int) -> WorkbookHistory:
        report = await self.shape(name)
        original = report.rows[day.day - 1].cells.get(str(column))
        if original is None:
            raise AppException(404, "报表字段不存在")
        record = self.records.get(sheet_key(name))
        position = address(day.day, column)
        batch = original.provenance.get("source_batch_id")
        revisions = await self.service.repo.cell_revisions(
            record.id if record else None,
            position,
            original.reading_id,
            UUID(batch) if isinstance(batch, str) else None,
            canonical_sheet(report.dataset),
            day,
            column,
        )
        names = await user_display_names(
            self.service.db, {item.created_by for item in revisions if item.created_by}
        )
        changes = []
        for item in revisions:
            payload = item.payload
            after: str | None
            source = str(payload.get("source") or "platform")
            if item.entity_kind == "workbook_edit":
                # A single revision can contain an entire monthly workbook.
                patch = payload.get("changes")
                cells = patch.get("cells") if isinstance(patch, dict) else None
                if not isinstance(cells, list):
                    continue
                change = next(
                    (
                        WorkbookCellEdit.model_validate(edit)
                        for edit in cells
                        if isinstance(edit, dict)
                        and edit.get("day") == day.day
                        and edit.get("column") == column
                    ),
                    None,
                )
                if change is None:
                    continue
                previous = payload.get("before_cells")
                prior = previous.get(position) if isinstance(previous, dict) else None
                before = (
                    str(prior.get("content") or "空白")
                    if isinstance(prior, dict)
                    else None
                )
                after = (change.input.content or "空白") if change.input else "恢复来源"
                if source == "platform":
                    source = "workbook_edit"
            else:
                before = (
                    str(payload["before"])
                    if payload.get("before") is not None
                    else None
                )
                after = (
                    str(payload["value"]) if payload.get("value") is not None else None
                )
                if item.entity_kind == "workbook_number":
                    source = "manual"
            changes.append(
                WorkbookChange(
                    version=item.version,
                    source=source,
                    before=before,
                    after=after,
                    actor=names.get(item.created_by, "已停用用户")
                    if item.created_by
                    else "系统",
                    reason=item.reason,
                    created_at=item.created_at,
                )
            )
        return WorkbookHistory(original=original, changes=changes)

    async def formula_links(self) -> dict[Position, LinkedFormula]:
        month = await self.workbook.number_month(self.period.year, self.period.month)
        changed = {
            (n, pos)
            for n, definition in self.definitions.items()
            for pos in definition.cells
        }
        changed.update(
            (sheet_key(n), address(d.day, j))
            for (n, d, j), (c, _) in month.values.items()
            if c.version
        )

        self._changed = changed
        if changed:
            graph = FormulaLinks(self.period)
            graph.numbers(month)
            if self.workbook.source_workbook:
                graph.archive(self.workbook.source_workbook, month)
            return graph.affected(changed)
        return {}

    async def next_readings(self, grid: MonthlyGrid) -> None:
        """Use the next month’s first counters for the final day."""
        following = self.period + timedelta(days=self.length)
        for name in (SOURCE_CATEGORIES.keys() - {"电量"}) & grid.standard:
            if not any(
                grid.result(name, address(self.length, int(col))).value is not None
                for col in grid.columns[name]
            ):
                continue
            if self._next is None:
                # Keep the current period's readings, archive and edits isolated.
                self._next = type(self.workbook)(self.service)
            next_edits = await self._next.edits(following.year, following.month)
            source = await next_edits.shape(name)
            if standard_layout(source):
                # Only the dated input row is in scope. A user formula must not
                # cause unbounded traversal of later monthly workbooks.
                first = MonthlyGrid({name: source}, next_edits.definitions)
                for column in source.rows[0].cells:
                    pos = address(self.length + 1, int(column))
                    cell = first.result(name, address(1, int(column)))
                    grid.boundary[name, pos] = cell
                    if (
                        cell.edit_input is not None
                        or cell.provenance.get("source_kind") == "manual"
                    ):
                        self._changed.add((name, pos))

    async def report(self, name: str) -> WorkbookReport:
        key = sheet_key(name)
        report = await self.shape(name)
        if (
            self._links is None
            or self._linked_source is not self.workbook.source_workbook
        ):
            self._links = await self.formula_links()
            self._linked_source = self.workbook.source_workbook
        links = self._links.copy()
        defaults = add_defaults(report, links)
        if (
            not defaults
            and key not in self.records
            and not any(n == key for n, _ in links)
        ):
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
        expressions: dict[str, list[str]] = {}
        for (name_key, _), link in links.items():
            if link.expression:
                expressions.setdefault(name_key, []).append(link.expression)
        pending = [key]
        while pending:
            current = pending.pop()
            if current in visited:
                continue
            visited.add(current)
            definition = self.definitions.get(current)
            formulas = expressions.get(current, [])
            if current != key:
                formulas.extend(add_defaults(reports[current], links))
            if definition:
                for position in definition.cells:
                    links.pop((current, position), None)
                formulas.extend(
                    entry.content
                    for entry in definition.cells.values()
                    if entry.kind == "formula"
                )
            for formula in formulas:
                for match in GRID_REFERENCE.finditer(formula):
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
        grid = MonthlyGrid(reports, self.definitions, links)

        if any(link.template for link in links.values()):
            await self.next_readings(grid)
        definition = self.definitions.get(key)
        if key in self.records:
            report.edit_version = self.records[key].version
        for row in report.rows:
            # Yield between days without moving request-owned models to a thread.
            await asyncio.sleep(0)
            for column in report.columns:
                position = address(row.date.day, int(column.key))
                if (definition and position in definition.cells) or (
                    key,
                    position,
                ) in links:
                    result = grid.result(key, position)
                    original = row.cells[column.key]
                    # A cached total alone is still useful as history. Never
                    # feed this fallback into another formula.
                    if (
                        result.status == "source_blank"
                        and result.provenance.get("template")
                        and original.value is not None
                        and not grid.affected_by_edit((key, position), self._changed)
                    ):
                        result = original.model_copy(
                            update={
                                "provenance": {
                                    **original.provenance,
                                    "formula": result.provenance["formula"],
                                    "template": "october",
                                    "template_status": "missing_dependency",
                                }
                            }
                        )
                    row.cells[column.key] = result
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
        report = await self.report(payload.dataset)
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
        originals: dict[str, JsonValue] = {}
        for edit in payload.cells:
            if edit.day > self.length or edit.column not in columns:
                raise workbook_error(422, "CELL", "单元格超出本月日期或字段范围")
            position = address(edit.day, edit.column)
            original = report.rows[edit.day - 1].cells.get(str(edit.column))
            if original and position not in current.cells:
                formula = original.provenance.get("formula")
                if (
                    isinstance(formula, str)
                    or original.value is not None
                    or original.calculated_value is not None
                    or original.status == "pending_review"
                ):
                    value = original.value
                    if value is None:
                        value = original.calculated_value
                    content = str(value) if value is not None else "待核对"
                    if isinstance(formula, str):
                        content = formula
                    originals[position] = {"content": content}
            if not payload.reason and (
                position in current.cells or position in originals
            ):
                raise workbook_error(
                    422, "REASON", "覆盖或恢复已有数据必须填写更正原因"
                )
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
                    else originals.get(position)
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
        self._links = None
        return await self.report(payload.dataset)
