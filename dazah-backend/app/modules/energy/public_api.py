"""Stored assessments only, never load a workbook for the control plane."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.energy.metrics import electricity_history
from app.platform.identity.models import User
from app.shared.metric_history import QualitySummary


async def electricity_quality(db: AsyncSession, actor: User) -> list[QualitySummary]:
    history = electricity_history(db, actor)
    summaries = [await history.latest("electricity"), await history.latest("forecast")]
    return [item for item in summaries if item]
