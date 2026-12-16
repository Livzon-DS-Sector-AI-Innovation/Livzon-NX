from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.equipment.models.downtime import DowntimeEvent, DowntimeImpact
from app.modules.equipment.page_scope import require_workshop
from app.modules.equipment.schemas.downtime import DowntimeOut, ImpactOut


def stopped_minutes(
    events: Iterable[DowntimeEvent], start: datetime, end: datetime, now: datetime
) -> int:
    intervals: dict[UUID, list[tuple[datetime, datetime]]] = defaultdict(list)
    for event in events:
        left = max(start, event.started_at)
        right = min(end, now, event.ended_at or now)
        if left < right:
            intervals[event.equipment_id].append((left, right))
    seconds = 0.0
    for ranges in intervals.values():
        previous_end = start
        for left, right in sorted(ranges):
            seconds += max(0.0, (right - max(left, previous_end)).total_seconds())
            previous_end = max(previous_end, right)
    return int(seconds // 60)


def validate_interval(start: datetime, end: datetime | None, now: datetime) -> None:
    if start > now or (end is not None and (end <= start or end > now)):
        raise HTTPException(422, "请核对实际停机和恢复时间")


def as_event(row: DowntimeEvent, impacts: Iterable[DowntimeImpact]) -> DowntimeOut:
    return DowntimeOut.model_validate(row).model_copy(
        update={
            "impacts": [
                ImpactOut.model_validate(impact)
                for impact in sorted(
                    impacts, key=lambda item: (item.product, item.batch_no)
                )
            ]
        }
    )


async def event_for_write(
    db: AsyncSession, event_id: UUID, expected: int
) -> DowntimeEvent:
    row = await db.scalar(
        select(DowntimeEvent)
        .where(DowntimeEvent.id == event_id, DowntimeEvent.is_deleted.is_(False))
        .with_for_update()
    )
    if row is None:
        raise HTTPException(404, "停机记录不存在")
    require_workshop(row.workshop_code)
    if row.revision != expected:
        raise HTTPException(409, "停机记录已更新，请刷新后再提交")
    return row
