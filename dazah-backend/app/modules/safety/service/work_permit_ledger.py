"""Query the local copy of the work permit ledger."""

from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.modules.safety.models import MiaoWorkPermit

BJ = ZoneInfo("Asia/Shanghai")

# 台账状态筛选全集（无 active：妙搭用 signing=待签字/pending=审批中）
_PERMIT_STATUSES = (
    "draft",
    "signing",
    "pending",
    "approved",
    "rejected",
    "completed",
    "cancelled",
)


async def list_mirrored_permits(
    db: AsyncSession,
    *,
    permit_type: str | None = None,
    status: str | None = None,
    keyword: str | None = None,
    permit_no: str | None = None,
    created_from: date | None = None,
    created_to: date | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[MiaoWorkPermit], int]:
    conditions: list[ColumnElement[bool]] = [MiaoWorkPermit.is_deleted.is_(False)]
    if permit_type:
        conditions.append(MiaoWorkPermit.permit_type == permit_type.strip().upper())
    if permit_no:
        conditions.append(MiaoWorkPermit.permit_no == permit_no.upper())
    if status:
        normalized = status.strip().lower()
        if normalized not in _PERMIT_STATUSES:
            raise AppException(status_code=400, message="状态参数非法")
        conditions.append(MiaoWorkPermit.status == normalized)
    if keyword and keyword.strip():
        pattern = f"%{keyword.strip()}%"
        conditions.append(
            or_(
                MiaoWorkPermit.permit_no.ilike(pattern),
                MiaoWorkPermit.content.ilike(pattern),
                MiaoWorkPermit.location.ilike(pattern),
                MiaoWorkPermit.applicant_name.ilike(pattern),
            )
        )
    if created_from is not None:
        conditions.append(
            MiaoWorkPermit.created_at_miao
            >= datetime.combine(created_from, time.min, tzinfo=BJ)
        )
    if created_to is not None:
        conditions.append(
            MiaoWorkPermit.created_at_miao
            <= datetime.combine(created_to, time.max, tzinfo=BJ)
        )
    total = (
        await db.execute(
            select(func.count()).select_from(MiaoWorkPermit).where(*conditions)
        )
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(MiaoWorkPermit)
                .where(*conditions)
                .order_by(
                    MiaoWorkPermit.created_at_miao.desc().nulls_last(),
                    MiaoWorkPermit.permit_no.desc(),
                )
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        )
        .scalars()
        .all()
    )
    return list(rows), int(total or 0)
