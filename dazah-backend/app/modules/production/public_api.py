"""Read-only governance summary for authorized administrators."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production.metrics import plan_history
from app.platform.identity.models import User
from app.shared.metric_history import QualitySummary


async def plan_quality(db: AsyncSession, actor: User) -> list[QualitySummary]:
    latest = await plan_history(db, actor).latest("plan")
    return [latest] if latest else []
