"""Read-only production references to equipment downtime."""

from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.equipment.models.downtime import DowntimeEvent, DowntimeImpact
from app.modules.equipment.models.repair_ledger import RepairRecord
from app.modules.equipment.schemas.downtime import DowntimeOut
from app.modules.equipment.service.downtime import as_event
from app.platform.identity.models import User
from app.platform.identity.page_permissions import PagePermissionService


async def downtime_workshops(
    db: AsyncSession, actor: User, *, write: bool = False
) -> set[str] | None:
    if actor.role == "admin":
        return None
    codes: set[str] = set()
    permission = "operate" if write else "query"
    for grant in await PagePermissionService().effective_grants(db, user=actor):
        if (
            grant.page_key != "equipment:summary"
            or permission not in grant.permissions
            or grant.data_scope.scope_type not in {"all", "not_applicable"}
        ):
            continue
        sources = grant.role_sources if grant.source == "role" else [grant]
        for source in sources:
            # Role sources can retain legacy department grants for the menu.
            # Only valid workshop grants may authorize reading or writing.
            if (
                permission not in source.permissions
                or source.data_scope.scope_type not in {"all", "not_applicable"}
            ):
                continue
            if source.visible_sections is None:
                if grant.visible_sections is None:
                    return None
                codes.update(grant.visible_sections)
            elif grant.visible_sections is None:
                codes.update(source.visible_sections)
            else:
                codes.update(set(source.visible_sections) & set(grant.visible_sections))
    return codes


async def workshop_equipment_dates(
    db: AsyncSession, actor: User, workshop: str, tanks: set[str], since: date
) -> tuple[list[tuple[str, datetime]], list[tuple[str, date]]]:
    """Only expose dates for the permitted workshop and exact scheduled tanks."""
    allowed = await downtime_workshops(db, actor)
    if not tanks or (allowed is not None and workshop not in allowed):
        return [], []
    stops = await db.execute(
        select(DowntimeEvent.equipment_name, DowntimeEvent.started_at)
        .where(
            DowntimeEvent.workshop_code == workshop,
            DowntimeEvent.equipment_name.in_(tanks),
            DowntimeEvent.is_deleted.is_(False),
            DowntimeEvent.ended_at.is_(None),
        )
        .order_by(DowntimeEvent.started_at.desc())
        .limit(500)
    )
    repairs = await db.execute(
        select(RepairRecord.equipment_text, RepairRecord.repaired_at)
        .where(
            RepairRecord.workshop_code == workshop,
            RepairRecord.equipment_text.in_(tanks),
            RepairRecord.is_deleted.is_(False),
            RepairRecord.repaired_at >= since,
        )
        .order_by(RepairRecord.repaired_at)
        .limit(2000)
    )
    return (
        [(name, at) for name, at in stops],
        [(name, day) for name, day in repairs if name and day],
    )


async def batch_downtime(
    db: AsyncSession, product: str, batch: str, workshops: set[str] | None
) -> list[DowntimeOut]:
    query = (
        select(DowntimeEvent, DowntimeImpact)
        .join(DowntimeImpact, DowntimeImpact.event_id == DowntimeEvent.id)
        .where(
            DowntimeImpact.product == product,
            DowntimeImpact.batch_no == batch,
            DowntimeImpact.is_deleted.is_(False),
            DowntimeEvent.is_deleted.is_(False),
        )
        .order_by(DowntimeEvent.started_at.desc(), DowntimeEvent.id)
    )
    if workshops is not None:
        query = query.where(DowntimeEvent.workshop_code.in_(workshops))
    return [
        as_event(event, [impact]) for event, impact in (await db.execute(query)).all()
    ]
