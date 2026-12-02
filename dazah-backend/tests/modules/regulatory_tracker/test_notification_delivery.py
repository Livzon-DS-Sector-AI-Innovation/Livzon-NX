"""Exercise the scheduled notice's transaction boundary with a fake provider."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, null, select, text, update

from app.modules.regulatory_tracker import repository as repo
from app.modules.regulatory_tracker.crawler.types import (
    BaseRegulationCrawlerAdapter,
    CrawledRegulationRecord,
    SiteListing,
)
from app.modules.regulatory_tracker.models import (
    DataChannel,
    DataSource,
    RegulatoryDocument,
    RegulatoryTrackerNotificationDispatch,
    RegulatoryTrackerNotificationRecord,
    RegulatoryTrackerNotificationSetting,
)
from app.modules.regulatory_tracker.scheduled import (
    RegulatoryTrackerNotificationRecoveryGenerator,
)
from app.modules.regulatory_tracker.services import (
    notification_service as notification,
)
from app.modules.regulatory_tracker.services import tracker_sync_service


@pytest.fixture
async def notice_fixture(mirror_session_factory) -> AsyncIterator[tuple[UUID, str]]:
    source_id, channel_id, document_id, setting_id = (uuid4() for _ in range(4))
    recipient = f"ou_test_{setting_id.hex}"
    async with mirror_session_factory() as db:
        db.add(DataSource(id=source_id, code=source_id.hex, name="Synthetic source"))
        await db.flush()
        db.add(DataChannel(
            id=channel_id, source_id=source_id, code="test", name="Synthetic channel",
        ))
        await db.flush()
        db.add_all([
            RegulatoryDocument(
                id=document_id, source_id=source_id, channel_id=channel_id,
                document_id="test", title="Synthetic update", content_hash="test-hash",
                filter_status="accepted", capture_date=date.today(),
            ),
            RegulatoryTrackerNotificationSetting(
                id=setting_id, is_enabled=True, recipient_open_id=recipient,
            ),
        ])
        await db.commit()
    try:
        yield document_id, recipient
    finally:
        async with mirror_session_factory() as db:
            await db.execute(delete(RegulatoryTrackerNotificationRecord).where(
                RegulatoryTrackerNotificationRecord.recipient_open_id == recipient,
            ))
            await db.execute(delete(RegulatoryTrackerNotificationDispatch).where(
                RegulatoryTrackerNotificationDispatch.recipient_open_id == recipient,
            ))
            await db.execute(delete(RegulatoryTrackerNotificationSetting).where(
                RegulatoryTrackerNotificationSetting.id == setting_id,
            ))
            await db.execute(delete(DataSource).where(DataSource.id == source_id))
            await db.commit()


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    monkeypatch.setattr(notification, "get_module_feishu_app_credentials", AsyncMock(
        return_value=("synthetic-app", "mock"),
    ))
    monkeypatch.setattr(
        notification, "resolve_feishu_notification_recipient",
        AsyncMock(return_value=("synthetic-user", "user_id")),
    )
    send = AsyncMock(return_value="om_synthetic_receipt")
    monkeypatch.setattr(notification, "send_user_card_with_message_id", send)
    return send


@pytest.mark.asyncio
@pytest.mark.parametrize("receipt_committed", [False, True])
async def test_daily_notification_does_not_resend_after_receipt_commit_failure(
    mirror_session_factory,
    notice_fixture: tuple[UUID, str],
    provider: AsyncMock,
    receipt_committed: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document_id, recipient = notice_fixture
    async with mirror_session_factory() as db:
        commit = db.commit

        async def fail_after_provider_acceptance() -> None:
            if provider.await_count:
                if receipt_committed:
                    await commit()
                raise ConnectionError("synthetic receipt commit failure")
            await commit()

        with patch.object(db, "commit", side_effect=fail_after_provider_acceptance):
            with pytest.raises(ConnectionError, match="receipt commit failure"):
                await notification.RegulatoryTrackerNotificationService(
                    db,
                ).send_update_notifications(document_ids=[str(document_id)])

    async with mirror_session_factory() as db:
        # Replay of the daily job leaves the committed batch to recovery.
        service = notification.RegulatoryTrackerNotificationService(db)
        replay = await service.send_update_notifications(
            document_ids=[str(document_id)],
        )
        assert replay == {"sent": 0, "skipped": 1, "failed": 0}
        await db.execute(update(RegulatoryTrackerNotificationSetting).where(
            RegulatoryTrackerNotificationSetting.recipient_open_id == recipient,
        ).values(header_template="New template"))
        await db.commit()
    provider.assert_awaited_once()
    dispatch_id = UUID(provider.await_args.kwargs["request_uuid"])
    assert "New template" not in provider.await_args.kwargs["content"]
    monkeypatch.setattr(notification, "_NOTIFICATION_TITLE", "New title")

    recovery = RegulatoryTrackerNotificationRecoveryGenerator()
    async with mirror_session_factory() as db:
        pending = await recovery.find_due(db)
        assert (dispatch_id in pending) is not receipt_committed
        await recovery.execute_one(db, dispatch_id)

    assert provider.await_count == (1 if receipt_committed else 2)
    if not receipt_committed:
        assert provider.await_args_list[0] == provider.await_args_list[1]
    async with mirror_session_factory() as db:
        assert dispatch_id not in await recovery.find_due(db)
        dispatch = await db.get(RegulatoryTrackerNotificationDispatch, dispatch_id)
        assert dispatch is not None and dispatch.message_id == "om_synthetic_receipt"
        receipt = await db.scalar(select(RegulatoryTrackerNotificationRecord).where(
            RegulatoryTrackerNotificationRecord.dispatch_id == dispatch_id,
        ))
        assert receipt is not None and receipt.notified_at is not None


@pytest.mark.asyncio
async def test_concurrent_daily_notifications_send_one_card(
    mirror_session_factory,
    notice_fixture: tuple[UUID, str],
    provider: AsyncMock,
) -> None:
    document_id, recipient = notice_fixture
    first_provider_call = asyncio.Event()
    release_provider = asyncio.Event()
    concurrent_pid: asyncio.Future[int] = asyncio.get_running_loop().create_future()

    async def send(**kwargs: object) -> str:
        first_provider_call.set()
        await release_provider.wait()
        return "om_synthetic_receipt"

    provider.side_effect = send

    async def run_notification(*, announce_connection: bool = False) -> dict:
        async with mirror_session_factory() as db:
            if announce_connection:
                pid = await db.scalar(text("SELECT pg_backend_pid()"))
                concurrent_pid.set_result(pid)
            service = notification.RegulatoryTrackerNotificationService(db)
            return await service.send_update_notifications(
                document_ids=[str(document_id)],
            )

    tasks = [asyncio.create_task(run_notification())]
    try:
        await asyncio.wait_for(first_provider_call.wait(), timeout=5)
        tasks.append(asyncio.create_task(run_notification(announce_connection=True)))
        pid = await asyncio.wait_for(concurrent_pid, timeout=5)
        async with mirror_session_factory() as observer, asyncio.timeout(5):
            while not await observer.scalar(
                text("SELECT cardinality(pg_blocking_pids(:pid)) > 0"), {"pid": pid},
            ):
                assert provider.await_count == 1 and not tasks[-1].done()
                await asyncio.sleep(0.01)
    finally:
        release_provider.set()
        outcomes = await asyncio.gather(*tasks, return_exceptions=True)
    provider.assert_awaited_once()
    assert all(isinstance(outcome, dict) for outcome in outcomes)
    async with mirror_session_factory() as db:
        receipts = (await db.scalars(select(RegulatoryTrackerNotificationRecord).where(
            RegulatoryTrackerNotificationRecord.recipient_open_id == recipient,
        ))).all()
        assert len(receipts) == 1 and receipts[0].notified_at is not None


@pytest.mark.asyncio
async def test_legacy_notification_receipt_excludes_only_its_version(
    mirror_session_factory,
    notice_fixture: tuple[UUID, str],
    provider: AsyncMock,
) -> None:
    document_id, recipient = notice_fixture
    async with mirror_session_factory() as db:
        await db.execute(update(RegulatoryDocument).where(
            RegulatoryDocument.id == document_id,
        ).values(content_hash=None))
        db.add(RegulatoryTrackerNotificationRecord(
            document_id=document_id, recipient_open_id=recipient,
            content_hash="", document_title="Legacy delivery",
        ))
        await db.commit()

        service = notification.RegulatoryTrackerNotificationService(db)
        counts = await service.send_update_notifications(
            document_ids=[str(document_id)],
        )
        assert counts == {"sent": 0, "skipped": 1, "failed": 0}
        provider.assert_not_awaited()

        await db.execute(update(RegulatoryDocument).where(
            RegulatoryDocument.id == document_id,
        ).values(content_hash="new-version"))
        await db.commit()
        counts = await service.send_update_notifications(
            document_ids=[str(document_id)],
        )
        assert counts == {"sent": 1, "skipped": 0, "failed": 0}
        provider.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["title", "detail"])
async def test_recrawl_notifies_only_when_official_content_changes(
    mirror_session_factory, notice_fixture: tuple[UUID, str], provider: AsyncMock,
    monkeypatch: pytest.MonkeyPatch, change: str,
) -> None:
    document_id, recipient = notice_fixture
    url = "https://example.invalid/ema/one"
    first = CrawledRegulationRecord(
        source_site="ema", document_id="test", title="Synthetic update",
        original_url=url, publish_date=date.today(),
        raw_data={"detail_content": "Official content", "general_url": url},
    )
    second_url = "https://example.invalid/ema/redirect"
    second = replace(
        first, original_url=second_url,
        raw_data={"general_url": second_url, "list_page_url": "page-2"},
    )
    if change == "title":
        changed = replace(second, title="New official title")
    else:
        changed = replace(second, raw_data={
            **second.raw_data, "detail_content": "Revised official content",
        })
    snapshots = iter([first, second, changed])

    class Adapter(BaseRegulationCrawlerAdapter):
        async def fetch_recent_documents(self) -> SiteListing:
            return SiteListing([next(snapshots)])

    monkeypatch.setattr(
        tracker_sync_service, "create_site_adapter", lambda _: Adapter(),
    )
    monkeypatch.setattr(
        tracker_sync_service.filter_service,
        "filter_record",
        lambda *args, **kwargs: (True, "fixture"),
    )
    summary = AsyncMock(side_effect=["First presentation", "New presentation"])
    monkeypatch.setattr(tracker_sync_service, "generate_short_summary", summary)

    async with mirror_session_factory() as db:
        document = await db.get(RegulatoryDocument, document_id)
        assert document is not None
        source = await db.get(DataSource, document.source_id)
        channel = await db.get(DataChannel, document.channel_id)
        assert source is not None and channel is not None
        tracker = tracker_sync_service.TrackerSyncService(db)
        service = notification.RegulatoryTrackerNotificationService(db)

        async def recrawl():
            result = await tracker.run_site(
                "ema", source_id=source.id, channel_id=channel.id,
            )
            await db.commit()
            return result

        async def send():
            return await service.send_update_notifications(
                document_ids=[str(document_id)],
            )

        assert (await recrawl())["totals"]["updated"] == 1
        initial_version = document.content_hash
        assert initial_version is not None and initial_version.startswith("source-v1:")
        assert (await send())["sent"] == 1
        await repo.update_document(db, document_id, {
            "ai_summary": "Completed previous analysis",
            "ai_analysis_status": "completed",
        })
        await db.commit()

        result = await recrawl()
        assert result["totals"]["unchanged"] == 1
        assert result["changed_document_ids"] == []
        assert document.content_hash == initial_version
        assert document.summary_text == "First presentation"
        assert document.ai_summary == "Completed previous analysis"
        assert document.source_url == second_url
        assert document.raw_data["detail_content"] == "Official content"
        assert await send() == {"sent": 0, "skipped": 1, "failed": 0}
        summary.assert_awaited_once()
        provider.assert_awaited_once()

        result = await recrawl()
        assert result["totals"]["updated"] == 1
        assert result["changed_document_ids"] == [str(document_id)]
        assert document.content_hash != initial_version
        assert document.summary_text == "New presentation"
        assert document.ai_analysis_status is None
        assert (await send())["sent"] == 1
        receipts = (await db.scalars(select(RegulatoryTrackerNotificationRecord).where(
            RegulatoryTrackerNotificationRecord.recipient_open_id == recipient,
        ))).all()
        assert {receipt.content_hash for receipt in receipts} == {
            initial_version, document.content_hash,
        }
    assert provider.await_count == 2
    assert summary.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "receipt", ["confirmed", "pending", "released", "unprovable", "other-content"],
)
async def test_legacy_summary_variants_require_verifiable_receipts(
    mirror_session_factory, notice_fixture: tuple[UUID, str], provider: AsyncMock,
    receipt: str,
) -> None:
    document_id, recipient = notice_fixture
    async with mirror_session_factory() as db:
        document = await db.get(RegulatoryDocument, document_id)
        assert document is not None
        document.raw_data = {"detail_content": "Unchanged official content"}
        document.summary_text = "Current presentation"
        content = repo.document_content_fields(document)
        document.content_hash = repo.build_document_content_hash(content)
        service = notification.RegulatoryTrackerNotificationService(db)
        initial_pending = await service._count_pending_documents(
            recipient_open_id=recipient, recent_days=7,
        )
        previous_summary = "Historical wording"
        historical = {**content, "summary_text": previous_summary}
        if receipt == "other-content":
            historical["raw_data"] = {"detail_content": "Different official content"}
        delivered = receipt in {"confirmed", "unprovable", "other-content"}
        db.add(RegulatoryTrackerNotificationRecord(
            document_id=document_id,
            recipient_open_id=recipient,
            content_hash=repo.build_document_content_hash(historical),
            document_title=document.title,
            summary_text="Unverifiable truncated…" if receipt == "unprovable" else (
                previous_summary
            ),
            notified_at=datetime.now(UTC) if delivered else null(),
            released_at=datetime.now(UTC) if receipt == "released" else None,
        ))
        await db.commit()
        after_receipt = await service._count_pending_documents(
            recipient_open_id=recipient, recent_days=7,
        )
        assert after_receipt == initial_pending - int(receipt == "confirmed")

        result = await service.send_update_notifications(
            document_ids=[str(document_id)],
        )
        covered = receipt in {"confirmed", "pending"}
        assert result == {
            "sent": int(not covered), "skipped": int(covered), "failed": 0,
        }
        assert provider.await_count == int(not covered)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("age", "retry_window_expired"),
        ("recipient", "recipient_setting_changed"),
        ("destination", "destination_changed"),
    ],
)
async def test_notification_recovery_holds_uncertain_receipt_for_review(
    mirror_session_factory,
    notice_fixture: tuple[UUID, str],
    provider: AsyncMock,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
    reason: str,
) -> None:
    document_id, recipient = notice_fixture
    provider.return_value = None
    async with mirror_session_factory() as db:
        service = notification.RegulatoryTrackerNotificationService(db)
        assert await service.send_update_notifications(
            document_ids=[str(document_id), str(document_id)],
        ) == {"sent": 0, "skipped": 0, "failed": 1}
        dispatch_id = UUID(provider.await_args.kwargs["request_uuid"])
        if change == "age":
            await db.execute(update(RegulatoryTrackerNotificationDispatch).where(
                RegulatoryTrackerNotificationDispatch.id == dispatch_id,
            ).values(created_at=datetime.now(UTC) - timedelta(hours=1)))
        elif change == "recipient":
            await db.execute(update(RegulatoryTrackerNotificationSetting).where(
                RegulatoryTrackerNotificationSetting.recipient_open_id == recipient,
            ).values(is_enabled=False))
        else:
            monkeypatch.setattr(
                notification, "resolve_feishu_notification_recipient",
                AsyncMock(return_value=("another-user", "user_id")),
            )
        await db.commit()

    recovery = RegulatoryTrackerNotificationRecoveryGenerator()
    async with mirror_session_factory() as db:
        await recovery.execute_one(db, dispatch_id)
        assert dispatch_id not in await recovery.find_due(db)
        dispatch = await db.get(RegulatoryTrackerNotificationDispatch, dispatch_id)
        assert dispatch is not None and dispatch.message_id is None
        assert dispatch.review_reason == reason
        receipt = await db.scalar(select(RegulatoryTrackerNotificationRecord).where(
            RegulatoryTrackerNotificationRecord.dispatch_id == dispatch_id,
        ))
        assert receipt is not None and receipt.notified_at is None
    provider.assert_awaited_once()
