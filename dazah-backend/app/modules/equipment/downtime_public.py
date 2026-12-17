"""Read-only production references to equipment downtime."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.equipment.models.downtime import DowntimeEvent, DowntimeImpact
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
