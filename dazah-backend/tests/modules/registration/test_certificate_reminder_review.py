from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import null
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.exceptions import AppException
from app.main import app_exception_handler
from app.modules.registration.api.certificates import router
from app.modules.registration.models.certificate import (
    RegistrationCertificateReminderNotification,
)
from app.modules.registration.repository import RegistrationCertificateRepository
from app.platform.identity.deps import get_current_user
from app.platform.identity.models import User


@pytest.mark.asyncio
async def test_review_records_evidence_and_releases_only_unsent_batches(
    db_session: AsyncSession,
) -> None:
    connection = await db_session.connection()
    async with AsyncSession(
        bind=connection,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    ) as session:
        await _exercise_review(session)


async def _exercise_review(session: AsyncSession) -> None:
    actor = User(name="核对测试")
    session.add(actor)
    await session.flush()

    sent_batch, unsent_batch, young_batch = uuid4(), uuid4(), uuid4()
    aged = datetime.now(UTC) - timedelta(minutes=6)
    notices = [
        RegistrationCertificateReminderNotification(
            entry_id=uuid4(),
            dispatch_id=batch_id,
            created_at=created_at,
            recipient_open_id="ou_review_fixture",
            recipient_name="核对测试通知人",
            reminder_days=90,
            notified_at=null(),
        )
        for batch_id, created_at in (
            (sent_batch, aged),
            (sent_batch, aged),
            (unsent_batch, aged - timedelta(seconds=1)),
            (young_batch, datetime.now(UTC)),
        )
    ]
    session.add_all(notices)
    await session.flush()

    app = FastAPI()
    app.include_router(router)
    app.add_exception_handler(AppException, app_exception_handler)
    app.dependency_overrides[get_db] = lambda: session
    app.dependency_overrides[get_current_user] = lambda: actor
    path = "/reminder-dispatches"
    sent = {"outcome": "sent", "message_id": "om_review", "note": "核对依据"}
    not_sent = {"outcome": "not_sent", "note": "确认该批未发出"}

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        listing = await client.get(path, params={"page_size": 50})
        assert listing.status_code == 200
        own_batches = {str(batch) for batch in (sent_batch, unsent_batch, young_batch)}
        items = [
            item for item in listing.json()["data"]["items"]
            if item["dispatch_id"] in own_batches
        ]
        assert [(item["dispatch_id"], item["record_count"]) for item in items] == [
            (str(sent_batch), 2), (str(unsent_batch), 1),
        ]
        assert items[0]["recipient_name"] == "核对测试通知人"

        early = await client.post(f"{path}/{young_batch}/review", json=not_sent)
        assert early.status_code == 409
        invalid = await client.post(
            f"{path}/{sent_batch}/review",
            json={"outcome": "sent", "message_id": "invalid", "note": "核对依据"},
        )
        assert invalid.status_code == 422
        for batch, payload, count in (
            (sent_batch, sent, 2),
            (unsent_batch, not_sent, 1),
        ):
            result = await client.post(f"{path}/{batch}/review", json=payload)
            assert result.status_code == 200
            assert result.json()["data"] == {
                "dispatch_id": str(batch),
                "outcome": payload["outcome"],
                "record_count": count,
            }
            repeated = await client.post(f"{path}/{batch}/review", json=not_sent)
            assert repeated.status_code == 404

    for notice in notices:
        await session.refresh(notice)
    assert all(
        notice.message_id == "om_review" and notice.notified_at is not None
        and notice.review_note == "核对依据" and notice.updated_by == actor.id
        for notice in notices[:2]
    )
    assert notices[2].cancelled_at is not None and notices[2].notified_at is None
    assert notices[2].review_note == not_sent["note"]
    assert notices[2].updated_by == actor.id
    assert notices[3].updated_by is None
    repository = RegistrationCertificateRepository(session)
    active = await repository.list_active_reminder_expiries(
        tuple(notice.entry_id for notice in notices), "ou_review_fixture", 90
    )
    assert {entry_id for entry_id, _ in active} == {
        notices[index].entry_id for index in (0, 1, 3)
    }
