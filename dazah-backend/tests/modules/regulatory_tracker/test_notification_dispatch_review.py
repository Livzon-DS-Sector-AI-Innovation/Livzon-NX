from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, null, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.main import app
from app.modules.regulatory_tracker import repository as repo
from app.modules.regulatory_tracker.models import (
    RegulatoryTrackerNotificationDispatch,
    RegulatoryTrackerNotificationRecord,
)
from app.modules.regulatory_tracker.services import notification_service
from app.platform.audit.models import AuditLog
from app.platform.identity.deps import get_current_user
from app.platform.identity.models import User
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.schemas import EffectivePageGrantOut, PageDataScopeInput

_PAGE = "registration:registration-settings"
_PATH = "/api/v1/registration/regulatory-notification-dispatches"


@pytest.mark.asyncio
async def test_review_routes_enforce_registration_settings_permissions(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = SimpleNamespace(id=uuid4(), name="测试用户", role="staff")
    app.dependency_overrides[get_current_user] = lambda: user
    permissions = ["access", "query"]
    actions: list[str] = []

    async def grants(*args, **kwargs):
        return [EffectivePageGrantOut(
            page_key=_PAGE,
            module_code="registration",
            permissions=permissions,
            sensitive_actions=actions,
            data_scope=PageDataScopeInput(scope_type="all"),
            source="user",
        )]

    monkeypatch.setattr(PagePermissionService, "effective_grants", grants)
    headers = {"X-Dazah-Page-Key": _PAGE}
    review_url = f"{_PATH}/{uuid4()}/review"
    review = {"outcome": "not_sent", "note": "核对飞书会话无对应消息"}
    async def post_review() -> int:
        response = await client.post(review_url, json=review, headers=headers)
        return response.status_code

    assert (await client.get(_PATH, headers=headers)).status_code == 200
    assert (await client.get(_PATH, headers={
        "X-Dazah-Page-Key": "registration:regulation",
    })).status_code == 403
    assert await post_review() == 403
    permissions.append("operate")
    assert await post_review() == 403
    actions.append("sync_config")
    assert await post_review() == 404
    app.dependency_overrides[get_current_user] = lambda: None
    assert (await client.get(_PATH, headers=headers)).status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["sent", "not_sent"])
async def test_dispatch_review_records_evidence_and_releases_only_unsent_versions(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch,
    outcome: str,
) -> None:
    actor_id = uuid4()
    actor = User(id=actor_id, name="测试核对人员", role="admin")
    recipient = f"ou_test_{uuid4().hex}"
    aged, young, other = uuid4(), uuid4(), uuid4()
    aged_at = datetime.now(UTC) - timedelta(minutes=62)
    soon_at = datetime.now(UTC) - timedelta(minutes=10)
    db_session.add(actor)
    dispatches = [
        RegulatoryTrackerNotificationDispatch(
            id=batch_id, recipient_open_id=recipient, card_title="法规更新",
            card_content="合成卡片正文", destination_key="test-destination",
            review_reason="retry_window_expired", created_at=at,
        )
        for batch_id, at in ((aged, aged_at), (young, soon_at), (other, aged_at))
    ]
    db_session.add_all(dispatches)
    await db_session.flush()
    document_ids = [uuid4(), uuid4(), uuid4()]
    for dispatch, document in zip(dispatches, document_ids, strict=True):
        db_session.add(RegulatoryTrackerNotificationRecord(
            dispatch_id=dispatch.id, document_id=document, recipient_open_id=recipient,
            recipient_name="测试接收人", content_hash="version",
            document_title="示例法规", notified_at=null(),
        ))
    await db_session.commit()
    app.dependency_overrides[get_current_user] = lambda: actor
    sender = AsyncMock()
    monkeypatch.setattr(notification_service, "send_user_card_with_message_id", sender)
    try:
        listed = await client.get(_PATH, params={"status": "pending"})
        assert listed.status_code == 200
        own = {str(aged), str(young), str(other)}
        items = [item for item in listed.json()["data"]["items"]
                 if item["dispatch_id"] in own]
        assert {item["dispatch_id"] for item in items} == {str(aged), str(other)}
        assert {item["card_content"] for item in items} == {"合成卡片正文"}
        assert {item["recipient_name"] for item in items} == {"测试接收人"}

        data = {"outcome": outcome, "note": " 已查对应飞书会话 "}
        if outcome == "sent":
            data["message_id"] = "om_review_fixture"
        early = await client.post(f"{_PATH}/{young}/review", json=data)
        assert early.status_code == 409
        assert early.json()["detail"]["error_code"] == (
            "REGULATORY_NOTIFICATION_RECOVERY_ACTIVE"
        )
        failed = await client.post(f"{_PATH}/{aged}/review", json={**data, "note": " "})
        assert failed.status_code == 422
        review = await client.post(f"{_PATH}/{aged}/review", json=data)
        assert review.status_code == 200, review.text
        assert review.json()["data"]["record_count"] == 1
        assert review.json()["data"]["outcome"] == outcome
        duplicate = await client.post(f"{_PATH}/{aged}/review", json=data)
        assert duplicate.status_code == 409
        assert duplicate.json()["detail"]["error_code"] == (
            "REGULATORY_NOTIFICATION_ALREADY_HANDLED"
        )
        history = await client.get(_PATH, params={"status": "reviewed"})
        assert history.status_code == 200
        (entry,) = [item for item in history.json()["data"]["items"]
                    if item["dispatch_id"] in own]
        assert entry["dispatch_id"] == str(aged)
        assert entry["reviewer_name"] == actor.name
        assert entry["review_note"] == "已查对应飞书会话"
        assert entry["message_id"] == data.get("message_id")
        persisted = await db_session.get(
            RegulatoryTrackerNotificationDispatch, aged, populate_existing=True,
        )
        assert persisted is not None and persisted.updated_by == actor_id

        versions = [(document_ids[0], "version"), (document_ids[2], "version")]
        claimed = await repo.list_notification_versions(
            db_session, recipient_open_id=recipient, versions=versions,
            confirmed_only=False,
        )
        assert claimed == (set(versions) if outcome == "sent" else {versions[1]})
        records = (await db_session.scalars(select(
            RegulatoryTrackerNotificationRecord,
        ).where(
            RegulatoryTrackerNotificationRecord.recipient_open_id == recipient,
        ))).all()
        selected = next(record for record in records if record.dispatch_id == aged)
        assert (selected.notified_at is not None) is (outcome == "sent")
        assert (selected.released_at is not None) is (outcome == "not_sent")
        if outcome == "not_sent":
            # A subsequent scheduled run can claim the same version again.
            db_session.add(RegulatoryTrackerNotificationRecord(
                document_id=document_ids[0], recipient_open_id=recipient,
                content_hash="version", document_title="示例法规", notified_at=null(),
            ))
            await db_session.flush()
            await db_session.rollback()
        else:
            with pytest.raises(IntegrityError), db_session.no_autoflush:
                db_session.add(RegulatoryTrackerNotificationRecord(
                    document_id=document_ids[0], recipient_open_id=recipient,
                    content_hash="version", document_title="示例法规",
                    notified_at=null(),
                ))
                await db_session.flush()
            await db_session.rollback()
        sender.assert_not_awaited()
    finally:
        await db_session.rollback()
        await db_session.execute(delete(RegulatoryTrackerNotificationRecord).where(
            RegulatoryTrackerNotificationRecord.recipient_open_id == recipient,
        ))
        await db_session.execute(delete(RegulatoryTrackerNotificationDispatch).where(
            RegulatoryTrackerNotificationDispatch.id.in_([aged, young, other]),
        ))
        await db_session.execute(delete(AuditLog).where(
            AuditLog.user_id == actor_id, AuditLog.path.startswith(_PATH),
        ))
        await db_session.execute(delete(User).where(User.id == actor_id))
        await db_session.commit()
