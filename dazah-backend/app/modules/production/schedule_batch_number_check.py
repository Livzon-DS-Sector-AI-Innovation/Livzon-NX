"""Read-only batch number checks for FA schedules and draft workbooks."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production.schedule_anomaly_models import ScheduleAnomalyRecord
from app.modules.production.schedule_validation_service import (
    scheduled_batch_placements,
)


class BatchCheckSource(BaseModel):
    kind: Literal["archive", "draft"]
    file_name: str
    sheet_name: str
    archived_at: datetime | None = None
    archived_by: str | None = None
    batch_count: int = 0


class BatchCheckOccurrence(BaseModel):
    source_index: int
    planned_date: date
    tank_no: str | None


class BatchCheckFinding(BaseModel):
    batch_no: str
    conflicting_placements: bool
    reduction_date: date | None = None
    occurrences: list[BatchCheckOccurrence]


class ScheduleBatchNumberReport(BaseModel):
    sources: list[BatchCheckSource]
    checked_batch_count: int
    checked_reductions: bool
    findings: list[BatchCheckFinding]


@dataclass(frozen=True)
class BatchCheckInput:
    source: BatchCheckSource
    rows: list[list[Any]]


def normalize_batch_no(value: str) -> str:
    return value.strip().upper()


async def latest_recorded_reductions(
    db: AsyncSession, batch_numbers: set[str]
) -> dict[str, date]:
    if not batch_numbers:
        return {}

    anomaly = ScheduleAnomalyRecord
    normalized = func.upper(func.btrim(anomaly.batch_no))
    rows = await db.execute(
        select(normalized, func.max(anomaly.event_date))
        .where(
            anomaly.product_code == "FA",
            anomaly.anomaly_type == "reduced",
            anomaly.is_deleted.is_(False),
            anomaly.voided_at.is_(None),
            normalized.in_(batch_numbers),
        )
        .group_by(normalized)
    )
    return {batch_no: event_date for batch_no, event_date in rows.all()}


async def check_batch_numbers(
    db: AsyncSession, inputs: list[BatchCheckInput], *, check_reductions: bool
) -> ScheduleBatchNumberReport:
    sources: list[BatchCheckSource] = []
    candidates: set[str] = set()
    occurrences: dict[str, list[BatchCheckOccurrence]] = defaultdict(list)

    for index, item in enumerate(inputs):
        try:
            parsed = scheduled_batch_placements(item.rows)
        except (IndexError, ValueError):
            # Invalid date cells leave this source unchecked.
            parsed = []
        placements = {
            (normalize_batch_no(batch_no), planned_date, tank_no.upper() or None)
            for batch_no, planned_date, tank_no in parsed
            if batch_no
        }
        batches = {batch_no for batch_no, _, _ in placements}
        sources.append(item.source.model_copy(update={"batch_count": len(batches)}))
        if item.source.kind == "draft":
            candidates.update(batches)
        for batch_no, planned_date, tank_no in sorted(
            placements,
            key=lambda placement: (placement[0], placement[1], placement[2] or ""),
        ):
            occurrences[batch_no].append(
                BatchCheckOccurrence(
                    source_index=index, planned_date=planned_date, tank_no=tank_no
                )
            )

    reductions = (
        await latest_recorded_reductions(db, candidates) if check_reductions else {}
    )
    findings = []
    for batch_no in sorted(candidates):
        matches = occurrences[batch_no]
        different_days = len({match.planned_date for match in matches}) > 1
        different_tanks = len({match.tank_no for match in matches if match.tank_no}) > 1
        if different_days or different_tanks or batch_no in reductions:
            findings.append(
                BatchCheckFinding(
                    batch_no=batch_no,
                    conflicting_placements=different_days or different_tanks,
                    reduction_date=reductions.get(batch_no),
                    occurrences=matches,
                )
            )
    return ScheduleBatchNumberReport(
        sources=sources,
        checked_batch_count=len(candidates),
        checked_reductions=check_reductions,
        findings=findings,
    )
