"""附件审阅业务逻辑（Q1 拆分自 quality_management.py）。"""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ForbiddenException, NotFoundException
from app.modules.quality import repository
from app.modules.quality.page_access import attachment_review_scope
from app.modules.quality.schemas import (
    AttachmentReviewOut,
    CreateAttachmentReviewRequest,
)
from app.platform.identity.models import User


async def list_attachment_reviews(
    db: AsyncSession,
    deviation_id: uuid.UUID | None = None,
    capa_id: uuid.UUID | None = None,
    attachment_url: str | None = None,
    *,
    actor: User | None = None,
) -> list[dict[str, Any]]:
    """List attachment reviews with optional filters."""
    items = await repository.get_attachment_reviews(
        db,
        deviation_id,
        capa_id,
        attachment_url,
        scope=await attachment_review_scope(db, actor),
    )
    return [AttachmentReviewOut.model_validate(item).model_dump() for item in items]


async def create_attachment_review(
    db: AsyncSession,
    data: CreateAttachmentReviewRequest,
    reviewer_id: str,
    *,
    actor: User | None = None,
) -> dict[str, Any]:
    """Create a new attachment review."""
    scope = await attachment_review_scope(db, actor)
    if data.deviation_id is not None:
        deviation = await repository.get_deviation_by_id(db, data.deviation_id)
        if deviation is None:
            raise NotFoundException(resource="偏差")
        if scope is not None and not scope.deviation.allows(deviation.department):
            raise ForbiddenException(message="无权审阅该偏差的附件")
    if data.capa_id is not None:
        capa = await repository.get_capa_by_id(db, data.capa_id)
        if capa is None:
            raise NotFoundException(resource="CAPA")
        if scope is not None and not scope.capa.allows(capa.department):
            raise ForbiddenException(message="无权审阅该 CAPA 的附件")
    review = await repository.create_attachment_review(
        db,
        {
            **data.model_dump(),
            "reviewer_id": scope.reviewer_id if scope else uuid.UUID(reviewer_id),
            "review_time": datetime.now(UTC),
        },
    )
    return AttachmentReviewOut.model_validate(review).model_dump()


async def delete_attachment_review(
    db: AsyncSession, review_id: uuid.UUID, *, actor: User | None = None
) -> None:
    """Soft-delete an attachment review."""
    review = await repository.get_attachment_review_by_id(
        db,
        review_id,
        scope=await attachment_review_scope(db, actor),
    )
    if not review:
        raise NotFoundException(resource="附件审核")
    if not review.is_deleted:
        await repository.delete_attachment_review(db, review)
