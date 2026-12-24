"""Resolve Feishu assignments against the report for the reading month."""

from dataclasses import dataclass
from uuid import NAMESPACE_URL, uuid5

from app.modules.energy.ledger_fields import normalize_label, workbook_field_label
from app.modules.energy.ledger_schemas import (
    EntryCardFieldOption,
    MeterResponse,
    WorkbookReport,
)
from app.modules.energy.ledger_workbook_edits import WorkbookEdits, sheet_key


@dataclass(frozen=True)
class EntryCardSource:
    report: WorkbookReport
    options: dict[int, EntryCardFieldOption]
    workbook_mode: bool


async def entry_card_source(
    edits: WorkbookEdits,
    dataset: str,
    meters: list[MeterResponse],
    *,
    include_cells: bool = False,
) -> EntryCardSource:
    report = await (edits.report(dataset) if include_cells else edits.shape(dataset))
    workbook_mode = edits.uses_card_cells(report)
    names = [
        normalize_label(workbook_field_label(header))
        for header in report._source_headers or report._template_headers
    ]
    candidates = [meter for meter in meters if meter.definition.source_sheet == dataset]
    options: dict[int, EntryCardFieldOption] = {}
    for column in edits.feishu_columns(report) if workbook_mode else report.columns:
        position = int(column.key)
        original = names[position - 1] if position <= len(names) else ""
        if report.numbers_only:
            matches = [
                meter
                for meter in candidates
                if original
                and normalize_label(workbook_field_label(meter.definition.name))
                == original
                and (
                    names.count(original) == 1
                    or meter.definition.source_column == position
                )
            ]
        else:
            matches = [
                meter
                for meter in candidates
                if edits.workbook.matches(
                    "point:" + meter.definition.code,
                    meter.definition,
                    dataset,
                    position,
                )
            ]
        meter = matches[0] if len(matches) == 1 else None
        if not workbook_mode and (meter is None or column.value_kind != "reading"):
            continue
        if not workbook_mode and meter and edits.workbook.source_workbook:
            binding = edits.workbook.source_workbook.field_for(meter.definition)
            if binding is not None and binding["kind"] != "reading":
                continue
        # Preserve native assignments when a report field enables Feishu entry.
        # Unbound fields follow the imported header or the month that defines them.
        identity = original or f"{report.year}-{report.month}"
        assignment_id = (
            meter.id
            if meter
            else uuid5(
                NAMESPACE_URL,
                f"dazah:energy-card-field:{sheet_key(dataset)}:{position}:{identity}",
            )
        )
        options[position] = EntryCardFieldOption(
            point_id=assignment_id,
            name=column.label,
            unit=column.unit or (meter.definition.unit if meter else ""),
            column=position,
        )
    return EntryCardSource(report, options, workbook_mode)
