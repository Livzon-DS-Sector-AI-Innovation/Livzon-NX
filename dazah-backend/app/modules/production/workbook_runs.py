"""History of reads for an existing production workbook mirror."""

from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StrictBool
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production.models import ProductionFeishuReadSyncRun as Run


class WorkbookSchedule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    auto_sync: StrictBool
    version: UUID


class WorkbookRun(BaseModel):
    started_at: datetime
    completed_at: datetime
    trigger: Literal["manual", "scheduled"]
    outcome: Literal["updated", "unchanged", "failed"]
    version: UUID
    row_count: int
    error: str | None = None


def record_run(
    db: AsyncSession,
    resource_id: UUID,
    version: UUID,
    started: datetime,
    *,
    scheduled: bool,
    count: int = 0,
    changed: bool = False,
    error: str | None = None,
) -> None:
    trigger = "scheduled" if scheduled else "manual"
    result = "failed" if error else "updated" if changed else "unchanged"
    db.add(
        Run(
            resource_id=resource_id,
            mirror_version=version,
            status=f"{trigger}_{result}",
            started_at=started,
            completed_at=datetime.now(UTC),
            actual_count=count,
            error_message=error[:300] if error else None,
        )
    )


async def recent_runs(db: AsyncSession, resource_id: UUID) -> list[WorkbookRun]:
    rows = await db.scalars(
        select(Run)
        .where(
            Run.resource_id == resource_id,
            Run.is_deleted.is_(False),
            Run.completed_at.is_not(None),
            Run.status.in_(
                [
                    f"{trigger}_{outcome}"
                    for trigger in ("manual", "scheduled")
                    for outcome in ("updated", "unchanged", "failed")
                ]
            ),
        )
        .order_by(Run.started_at.desc())
        .limit(30)
    )
    return [
        WorkbookRun.model_validate(
            {
                "started_at": r.started_at,
                "completed_at": r.completed_at,
                "trigger": r.status.split("_")[0],
                "outcome": r.status.split("_")[1],
                "version": r.mirror_version,
                "row_count": r.actual_count,
                "error": r.error_message,
            }
        )
        for r in rows
    ]
