"""Operator reconciliation for certificate reminders without a receipt."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException, NotFoundException
from app.modules.registration.repository import RegistrationCertificateRepository
from app.modules.registration.schemas.certificate import (
    CertificateReminderDispatchReviewItem,
    CertificateReminderDispatchReviewPage,
    CertificateReminderReviewInput,
    CertificateReminderReviewResult,
)

# Give an in-progress scheduler item its existing five-minute execution budget.
_REVIEW_DELAY = timedelta(minutes=5)


async def list_certificate_reminder_reviews(
    session: AsyncSession, *, page: int, page_size: int
) -> CertificateReminderDispatchReviewPage:
    repository = RegistrationCertificateRepository(session)
    rows, total = await repository.list_dispatches_for_review(
        datetime.now(UTC) - _REVIEW_DELAY, page=page, page_size=page_size
    )
    return CertificateReminderDispatchReviewPage(
        items=[
            CertificateReminderDispatchReviewItem(
                dispatch_id=dispatch_id,
                recipient_name=recipient_name,
                attempted_at=attempted_at,
                record_count=record_count,
            )
            for dispatch_id, recipient_name, attempted_at, record_count in rows
            if dispatch_id is not None
        ],
        total=total,
    )


async def review_certificate_reminder(
    session: AsyncSession,
    dispatch_id: UUID,
    actor_id: UUID,
    data: CertificateReminderReviewInput,
) -> CertificateReminderReviewResult:
    repository = RegistrationCertificateRepository(session)
    await repository.serialize_write()
    claims = await repository.list_unconfirmed_reminders(dispatch_id)
    if not claims:
        raise NotFoundException("待核对发送批次")
    reviewed_at = datetime.now(UTC)
    if any(claim.created_at > reviewed_at - _REVIEW_DELAY for claim in claims):
        raise AppException(409, "本批提醒仍在发送处理期，请稍后核对")

    for claim in claims:
        claim.updated_by = actor_id
        claim.review_note = data.note
        if data.outcome == "sent":
            claim.message_id = data.message_id
            claim.notified_at = reviewed_at
        else:
            claim.cancelled_at = reviewed_at
    await session.commit()
    return CertificateReminderReviewResult(
        dispatch_id=dispatch_id, outcome=data.outcome, record_count=len(claims)
    )
