"""Human reconciliation of regulatory notification receipts."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException, NotFoundException
from app.modules.regulatory_tracker import repository as repo
from app.modules.regulatory_tracker.schemas.notification import (
    RegulatoryNotificationDispatchReviewItem,
    RegulatoryNotificationDispatchReviewPage,
    RegulatoryNotificationReviewInput,
    RegulatoryNotificationReviewResult,
)
from app.modules.regulatory_tracker.services.notification_service import (
    NOTIFICATION_RETRY_WINDOW,
    RegulatoryTrackerNotificationService,
)


async def list_dispatch_reviews(
    db: AsyncSession, *, reviewed: bool, page: int, page_size: int,
) -> RegulatoryNotificationDispatchReviewPage:
    rows, total = await repo.list_notification_dispatch_reviews(
        db, cutoff=datetime.now(UTC) - NOTIFICATION_RETRY_WINDOW,
        reviewed=reviewed, page=page, page_size=page_size,
    )
    return RegulatoryNotificationDispatchReviewPage(
        items=[
            RegulatoryNotificationDispatchReviewItem(
                dispatch_id=dispatch.id,
                recipient_name=recipient,
                attempted_at=dispatch.created_at,
                record_count=count,
                card_title=dispatch.card_title,
                card_content=dispatch.card_content,
                review_reason=dispatch.review_reason,
                reviewed_at=dispatch.reviewed_at,
                reviewer_name=dispatch.reviewer_name,
                review_note=dispatch.review_note,
                message_id=dispatch.message_id,
            )
            for dispatch, recipient, count in rows
            if dispatch.review_reason is not None
        ],
        total=total,
    )


async def review_dispatch(
    db: AsyncSession,
    dispatch_id: UUID,
    data: RegulatoryNotificationReviewInput,
    *,
    actor_id: UUID,
    actor_name: str,
) -> RegulatoryNotificationReviewResult:
    try:
        dispatch = await repo.get_notification_dispatch_for_update(db, dispatch_id)
        if dispatch is None:
            raise NotFoundException("法规通知批次")
        if dispatch.message_id is not None or dispatch.reviewed_at is not None:
            raise AppException(
                409, "本批次已有处理结果，请刷新核对记录",
                detail={"error_code": "REGULATORY_NOTIFICATION_ALREADY_HANDLED"},
            )
        reviewed_at = datetime.now(UTC)
        if (
            dispatch.review_reason is None
            or reviewed_at < dispatch.created_at + NOTIFICATION_RETRY_WINDOW
        ):
            raise AppException(
                409, "本批次仍处于发送或恢复阶段",
                detail={"error_code": "REGULATORY_NOTIFICATION_RECOVERY_ACTIVE"},
            )

        dispatch.reviewed_at = reviewed_at
        dispatch.updated_by = actor_id
        dispatch.reviewer_name = actor_name
        dispatch.review_note = data.note
        if data.outcome == "sent":
            dispatch.message_id = data.message_id
            count = await repo.mark_notification_records_sent(
                db, dispatch_id, reviewed_at,
            )
        else:
            count = await repo.release_notification_records(
                db, dispatch_id, reviewed_at,
            )
        if not count:
            raise AppException(
                409, "本批次没有可核对的通知记录",
                detail={"error_code": "REGULATORY_NOTIFICATION_NO_ACTIVE_RECORDS"},
            )

        settings = await RegulatoryTrackerNotificationService(
            db,
        ).get_notification_settings()
        result = RegulatoryNotificationReviewResult(
            dispatch_id=dispatch_id, outcome=data.outcome, record_count=count,
            pending_count=settings.pending_count,
        )
        await db.commit()
    except BaseException:
        await db.rollback()
        raise
    return result
