"""Version checks for concurrent regulatory ingestion and derived content."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import delete

from app.core import jobs, maintenance
from app.core.llm import (
    LLMConfigError,
    LLMOutputError,
    LLMProviderError,
    LLMRateLimitError,
)
from app.main import app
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
)
from app.modules.regulatory_tracker.services import (
    ai_analysis_service,
    document_jobs,
    model_request_coordination,
    summary_backfill_service,
    tracker_sync_service,
)
from app.platform.identity.deps import get_current_user

pytest_plugins = ("tests.maintenance_fixtures",)

_OBSERVED_AT = datetime(2026, 7, 14, 9, tzinfo=UTC)
_MODEL_RESULT = {
    "summary": "合成法规摘要",
    "key_points": ["合成要点"],
    "relevance_score": 0.8,
}


@dataclass
class _FixtureDocument:
    id: UUID
    payload: dict[str, Any]


@pytest.fixture
def analysis_redis(isolated_redis, monkeypatch):
    monkeypatch.setattr(model_request_coordination, "redis_client", isolated_redis)
    monkeypatch.setattr(document_jobs, "redis_client", isolated_redis)
    monkeypatch.setattr(model_request_coordination, "_POLL_SECONDS", 0.01)
    return isolated_redis


async def _manual_analysis(db, document) -> bool:
    candidate = ai_analysis_service.capture_analysis_input(document)
    return await ai_analysis_service.analyze_document_snapshot(db, candidate)


@pytest.fixture
def local_analysis_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    async def execute(_kind, _request, produce):
        return model_request_coordination.CoordinatedResult(
            await produce(), executed=True,
        )

    monkeypatch.setattr(ai_analysis_service, "coordinate_model_request", execute)


async def _analysis_key(redis) -> str:
    pattern = f"{model_request_coordination._KEY_PREFIX}analysis:v1:*"
    name, = [key async for key in redis.scan_iter(pattern)]
    return name


def test_existing_notification_content_hash_is_unchanged() -> None:
    payload = {
        "title": "合成法规",
        "publish_date": date(2026, 7, 14),
        "status_text": "发布",
        "source_site_code": "ema",
        "effective_date": date(2026, 8, 1),
        "summary_text": "合成摘要",
        "raw_data": {"nested": {"z": 1, "a": ["汉字", False]}},
    }
    expected = "5518deccfa77e616259c5ef9d32667167867041016876ebc97046ce0f5805bd3"
    assert repo.build_document_content_hash(payload) == expected


@pytest.fixture
async def fixture_document(mirror_session_factory) -> AsyncIterator[_FixtureDocument]:
    code = f"VERSION_TEST_{uuid4().hex[:30]}"
    try:
        async with mirror_session_factory() as db:
            source = await repo.create_data_source(db, {"name": code, "code": code})
            channel = await repo.create_data_channel(db, {
                "source_id": source.id, "name": code, "code": code,
                "list_url": "https://example.invalid/list", "adapter_name": "fixture",
            })
            payload = {
                "source_id": source.id,
                "channel_id": channel.id,
                "source_site_code": "ema",
                "title": f"Synthetic source {code}",
                "document_id": code,
                "source_url": f"https://example.invalid/{code}",
                "publish_date": date(2026, 7, 14),
                "summary_text": "old source summary",
                "raw_data": {"detail_content": "old source content"},
                "last_checked_at": _OBSERVED_AT,
            }
            document = await repo.create_document(db, payload)
            await db.commit()
        yield _FixtureDocument(document.id, payload)
    finally:
        async with mirror_session_factory() as db:
            await db.execute(delete(DataSource).where(DataSource.code == code))
            await db.commit()


@pytest.fixture
async def backfill_targets(fixture_document, mirror_session_factory, monkeypatch):
    site = fixture_document.payload["document_id"]
    monkeypatch.setattr(summary_backfill_service, "_DEFAULT_SITES", (site,))
    buckets: list[list[tuple[UUID, str]]] = [[], []]
    async with mirror_session_factory() as db:
        first = await db.get(RegulatoryDocument, fixture_document.id)
        first.source_site_code = site
        first.created_at = _OBSERVED_AT
        buckets[0].append((first.id, first.title))
        for index, published in enumerate((first.publish_date, None, None)):
            ref = f"{site}-{index}"
            row = await repo.create_document(db, {
                **fixture_document.payload, "document_id": ref, "title": ref,
                "source_url": f"https://example.invalid/{ref}",
                "source_site_code": site,
                "publish_date": published, "created_at": _OBSERVED_AT,
            })
            buckets[int(published is None)].append((row.id, row.title))
        await db.commit()
    return [target for bucket in buckets for target in sorted(bucket, reverse=True)]


@pytest.mark.asyncio
async def test_single_analysis_api_accepts_before_model_and_publishes_committed_result(
    client: AsyncClient, fixture_document, mirror_session_factory, analysis_redis,
    monkeypatch,
):
    owner = SimpleNamespace(id=uuid4(), name="合成任务提交人", role="admin")
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: owner)
    monkeypatch.setattr(document_jobs, "async_session_factory", mirror_session_factory)
    entered_model, release_model = asyncio.Event(), asyncio.Event()

    async def model(*_args, **_kwargs):
        entered_model.set()
        await release_model.wait()
        return _MODEL_RESULT

    provider = AsyncMock(side_effect=model)
    monkeypatch.setattr(ai_analysis_service.llm_client, "chat_json", provider)
    docs = "/api/v1/regulatory-documents"
    path = f"{docs}/{fixture_document.id}"
    try:
        async with asyncio.timeout(3):
            accepted = await client.post(f"{path}/analyze")
            await entered_model.wait()
        assert accepted.status_code == 202
        job_id = accepted.json()["data"]["job_id"]
        job_path = f"{path}/analysis-jobs/{job_id}"
        assert accepted.json()["code"] == 202
        assert (await client.get(job_path)).json()["data"]["status"] == "running"
        assert (await maintenance.active_work()).get("job") == 1

        repeated = await client.post(f"{path}/analyze")
        assert repeated.status_code == 202
        assert repeated.json()["data"]["job_id"] == job_id
        wrong_document = await client.get(f"{docs}/{uuid4()}/analysis-jobs/{job_id}")
        assert wrong_document.status_code == 404
        assert (await client.get(f"{docs}/analysis-jobs/{job_id}")).status_code == 404
        owner_id, owner.id = owner.id, uuid4()
        assert (await client.get(job_path)).status_code == 404
        owner.id = owner_id
    finally:
        release_model.set()

    async with asyncio.timeout(3):
        while (await maintenance.active_work()).get("job"):
            await asyncio.sleep(0.01)
    terminal = await client.get(job_path)
    assert terminal.json()["data"] == {
        "job_id": job_id, "status": "completed", "stats": None,
    }
    owner.id = uuid4()
    assert (await client.get(job_path)).status_code == 404
    async with mirror_session_factory() as db:
        document = await db.get(RegulatoryDocument, fixture_document.id)
        assert document.ai_summary == _MODEL_RESULT["summary"]
    provider.assert_awaited_once()
    assert (await client.post(f"{docs}/{uuid4()}/analyze")).status_code == 404


@pytest.mark.asyncio
async def test_batch_analysis_api_coalesces_submissions_and_honors_release_drain(
    client: AsyncClient, mirror_session_factory, analysis_redis, monkeypatch,
):
    actor = SimpleNamespace(id=uuid4(), name="合成批量提交人", role="admin")
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: actor)
    monkeypatch.setattr(document_jobs, "async_session_factory", mirror_session_factory)
    release_worker = asyncio.Event()
    stats = {"analyzed": 3, "failed": 1, "skipped": 3}

    async def run(_db, *, limit):
        assert limit == 7
        await release_worker.wait()
        return stats

    batch = AsyncMock(side_effect=run)
    monkeypatch.setattr(document_jobs, "analyze_new_documents", batch)
    docs = "/api/v1/regulatory-documents"
    try:
        async with asyncio.timeout(3):
            first, repeated = await asyncio.gather(*(
                client.post(f"{docs}/analyze", params={"limit": 7}) for _ in range(2)
            ))
        assert first.status_code == repeated.status_code == 202
        assert first.json()["data"] == repeated.json()["data"]
        job_id = first.json()["data"]["job_id"]
        job_path = f"{docs}/analysis-jobs/{job_id}"
        assert (await client.get(job_path)).json()["data"]["status"] == "running"

        await analysis_redis.set(maintenance.STATE_KEY, "draining")
        denied = await client.post(f"{docs}/analyze", params={"limit": 8})
        assert denied.status_code == 503
        assert (await maintenance.active_work()).get("job") == 1
    finally:
        release_worker.set()

    async with asyncio.timeout(3):
        while (await maintenance.active_work()).get("job"):
            await asyncio.sleep(0.01)
    await analysis_redis.delete(maintenance.STATE_KEY)
    assert (await client.get(job_path)).json()["data"] == {
        "job_id": job_id, "status": "completed", "stats": stats,
    }
    batch.assert_awaited_once()


@pytest.mark.asyncio
async def test_interrupted_analysis_job_has_a_terminal_status_and_can_be_retried(
    client: AsyncClient, mirror_session_factory, analysis_redis, monkeypatch,
):
    actor = SimpleNamespace(id=uuid4(), name="合成任务恢复用户", role="admin")
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: actor)
    monkeypatch.setattr(document_jobs, "async_session_factory", mirror_session_factory)
    started = asyncio.Event()

    async def wait_for_release(_db, *, limit):
        started.set()
        await asyncio.Event().wait()

    run = AsyncMock(side_effect=wait_for_release)
    monkeypatch.setattr(document_jobs, "analyze_new_documents", run)
    docs = "/api/v1/regulatory-documents"
    accepted = await client.post(f"{docs}/analyze")
    assert accepted.status_code == 202
    job_id = accepted.json()["data"]["job_id"]
    async with asyncio.timeout(3):
        await started.wait()
    task, = jobs._running_tasks
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    # The receipt is terminal while the release barrier retains uncertain work.
    assert await maintenance.active_work() == {"job": 1}
    terminal = await client.get(f"{docs}/analysis-jobs/{job_id}")
    assert terminal.json()["data"]["status"] == "interrupted"

    run.side_effect = None
    run.return_value = {"analyzed": 0, "failed": 0, "skipped": 0}
    repeated = await client.post(f"{docs}/analyze")
    assert repeated.status_code == 202
    assert repeated.json()["data"]["job_id"] != job_id
    async with asyncio.timeout(3):
        await asyncio.gather(*jobs._running_tasks)
    assert await maintenance.active_work() == {"job": 1}
    assert run.await_count == 2


@pytest.mark.asyncio
async def test_summary_backfill_returns_owner_receipts_and_continues_in_order(
    client: AsyncClient, backfill_targets, mirror_session_factory, analysis_redis,
    monkeypatch,
) -> None:
    actor = SimpleNamespace(id=uuid4(), role="admin", name="合成回填提交人")
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: actor)
    monkeypatch.setattr(document_jobs, "async_session_factory", mirror_session_factory)
    entered, release = asyncio.Event(), asyncio.Event()

    async def generate(*, title, **_kwargs):
        if title == backfill_targets[0][1]:
            entered.set()
            await release.wait()
        return "合成回填摘要"

    model = AsyncMock(side_effect=generate)
    monkeypatch.setattr(summary_backfill_service, "generate_short_summary", model)
    docs = "/api/v1/regulatory-documents"
    path = f"{docs}/backfill-summaries?limit=1"
    try:
        async with asyncio.timeout(3):
            accepted = await client.post(path)
            await entered.wait()
        assert accepted.status_code == accepted.json()["code"] == 202
        job_id = accepted.json()["data"]["job_id"]
        job_path = f"{docs}/backfill-summaries/{job_id}"
        assert (await client.post(path)).json()["data"]["job_id"] == job_id
        assert (await client.get(job_path)).json()["data"]["status"] == "running"
        assert (await client.get(f"{docs}/analysis-jobs/{job_id}")).status_code == 404
        owner, actor.id = actor.id, uuid4()
        assert (await client.get(job_path)).status_code == 404
        actor.id = owner
    finally:
        release.set()

    for index, (document_id, _title) in enumerate(backfill_targets):
        async with asyncio.timeout(3):
            await asyncio.gather(*jobs._running_tasks)
        response = await client.get(job_path)
        assert response.status_code == 200
        receipt = response.json()["data"]
        assert receipt["status"] == "completed"
        stats = receipt["stats"]
        cursor = stats.pop("next_cursor")
        assert stats == {
            "checked": 1, "updated": 1, "unchanged": 0, "skipped": 0,
            "deadline_reached": False,
        }
        async with mirror_session_factory() as db:
            row = await db.get(RegulatoryDocument, document_id)
            assert row.summary_text == "合成回填摘要"
        if index == len(backfill_targets) - 1:
            assert cursor is None
            break
        assert cursor["document_id"] == str(document_id)
        accepted = await client.post(path, json=cursor)
        assert accepted.status_code == 202
        job_path = f"{docs}/backfill-summaries/{accepted.json()['data']['job_id']}"
    assert [call.kwargs["title"] for call in model.await_args_list] == [
        title for _doc_id, title in backfill_targets
    ]


@pytest.mark.asyncio
async def test_summary_backfill_soft_deadline_commits_and_resumes_from_last_document(
    backfill_targets, mirror_session_factory, monkeypatch,
) -> None:
    monkeypatch.setattr(summary_backfill_service, "_CHUNK_SIZE", 2)
    monkeypatch.setattr(summary_backfill_service, "_PREPARATION_SECONDS", 1.0)

    async def generate(*, title, **_kwargs):
        if title == backfill_targets[-1][1]:
            await asyncio.Event().wait()
        return "截止时间前已生成的摘要"

    monkeypatch.setattr(summary_backfill_service, "generate_short_summary", generate)
    async with mirror_session_factory() as db:
        result = await summary_backfill_service.backfill_document_summaries(db)
    assert result.deadline_reached is True
    assert result.checked == result.updated == 3
    assert result.skipped == result.unchanged == 0
    assert result.next_cursor is not None
    assert result.next_cursor.document_id == backfill_targets[2][0]

    resumed = AsyncMock(return_value="续跑的摘要")
    monkeypatch.setattr(summary_backfill_service, "generate_short_summary", resumed)
    async with mirror_session_factory() as db:
        for index, (document_id, _title) in enumerate(backfill_targets):
            row = await db.get(RegulatoryDocument, document_id)
            expected = "截止时间前已生成的摘要" if index < 3 else "old source summary"
            assert row.summary_text == expected
        final = await summary_backfill_service.backfill_document_summaries(
            db, cursor=result.next_cursor,
        )
        assert final.checked == final.updated == 1
        assert final.next_cursor is None
        row = await db.get(RegulatoryDocument, backfill_targets[-1][0])
        assert row.summary_text == "续跑的摘要"
    assert resumed.await_args.kwargs["title"] == backfill_targets[-1][1]


@pytest.mark.asyncio
async def test_summary_backfill_rolls_back_the_failed_chunk_and_keeps_committed_chunks(
    client: AsyncClient, backfill_targets, mirror_session_factory, analysis_redis,
    monkeypatch, caplog,
) -> None:
    actor = SimpleNamespace(id=uuid4(), role="admin", name="合成异常回填提交人")
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: actor)
    monkeypatch.setattr(document_jobs, "async_session_factory", mirror_session_factory)
    monkeypatch.setattr(summary_backfill_service, "_CHUNK_SIZE", 2)
    monkeypatch.setattr(
        summary_backfill_service, "generate_short_summary",
        AsyncMock(return_value="已提交的回填摘要"),
    )
    update_document = repo.update_document

    async def fail_last(db, document_id, data, **kwargs):
        if document_id == backfill_targets[-1][0]:
            raise RuntimeError("synthetic private persistence diagnostics")
        return await update_document(db, document_id, data, **kwargs)

    monkeypatch.setattr(repo, "update_document", fail_last)
    path = "/api/v1/regulatory-documents/backfill-summaries"
    accepted = await client.post(path)
    assert accepted.status_code == 202
    job_id = accepted.json()["data"]["job_id"]
    async with asyncio.timeout(3):
        await asyncio.gather(*jobs._running_tasks)
    terminal = await client.get(f"{path}/{job_id}")
    assert terminal.status_code == 200
    assert terminal.json()["data"] == {
        "job_id": job_id, "status": "failed", "stats": None,
    }
    assert job_id in caplog.text and "RuntimeError" in caplog.text
    assert "synthetic private persistence diagnostics" not in caplog.text
    async with mirror_session_factory() as db:
        for index, (document_id, _title) in enumerate(backfill_targets):
            row = await db.get(RegulatoryDocument, document_id)
            expected = "已提交的回填摘要" if index < 2 else "old source summary"
            assert row.summary_text == expected


@pytest.mark.asyncio
async def test_delayed_site_request_does_not_replace_newer_snapshot(
    fixture_document, mirror_session_factory, monkeypatch,
):
    entered = asyncio.Event()
    resume = asyncio.Event()
    input_data = fixture_document.payload

    class Adapter(BaseRegulationCrawlerAdapter):
        def __init__(self, *, older: bool) -> None:
            self.older = older

        async def fetch_recent_documents(self):
            if self.older:
                entered.set()
                await resume.wait()
            return SiteListing([CrawledRegulationRecord(
                source_site="ema", document_id=input_data["document_id"],
                title=input_data["title"], original_url=input_data["source_url"],
                publish_date=input_data["publish_date"],
                raw_data={"detail_content": "older" if self.older else "newer"},
            )])

    adapters = iter([Adapter(older=True), Adapter(older=False)])
    monkeypatch.setattr(
        tracker_sync_service, "create_site_adapter", lambda _code: next(adapters),
    )
    monkeypatch.setattr(
        tracker_sync_service.filter_service, "filter_record",
        lambda *args, **kwargs: (True, "fixture"),
    )
    monkeypatch.setattr(
        tracker_sync_service, "generate_short_summary", AsyncMock(return_value="摘要"),
    )

    async def ingest():
        async with mirror_session_factory() as db:
            source = await db.get(DataSource, input_data["source_id"])
            channel = await db.get(DataChannel, input_data["channel_id"])
            service = tracker_sync_service.TrackerSyncService(db)
            result = await service.run_site(
                "ema", source_id=source.id, channel_id=channel.id,
            )
            await db.commit()
            return result

    async with asyncio.timeout(8), asyncio.TaskGroup() as group:
        earlier = group.create_task(ingest())
        await entered.wait()
        later = await ingest()
        resume.set()

    assert later["totals"]["updated"] == 1
    assert earlier.result()["totals"]["unchanged"] == 1
    assert earlier.result()["changed_document_ids"] == []
    async with mirror_session_factory() as db:
        row = await db.get(RegulatoryDocument, fixture_document.id)
        assert row.raw_data["detail_content"] == "newer"
        assert row.last_checked_at > _OBSERVED_AT


@pytest.mark.asyncio
@pytest.mark.usefixtures("local_analysis_requests")
@pytest.mark.parametrize("legacy_hash", [False, True], ids=["stored-hash", "null-hash"])
async def test_analysis_skips_revision_changed_while_waiting_for_model(
    legacy_hash, fixture_document, mirror_session_factory, monkeypatch,
):
    doc_id = fixture_document.id
    if not legacy_hash:
        async with mirror_session_factory() as db:
            await repo.update_document(db, doc_id, {"content_hash": "version-1"})
            await db.commit()
    entered = asyncio.Event()
    resume = asyncio.Event()

    async def model(messages, **kwargs):
        assert "old source content" in messages[-1]["content"]
        entered.set()
        await resume.wait()
        return _MODEL_RESULT

    monkeypatch.setattr(ai_analysis_service.llm_client, "chat_json", AsyncMock(
        side_effect=model,
    ))

    async def analyze():
        async with mirror_session_factory(expire_on_commit=True) as db:
            return await ai_analysis_service.analyze_documents_by_ids(db, [doc_id])

    async with asyncio.timeout(8), asyncio.TaskGroup() as group:
        analysis = group.create_task(analyze())
        await entered.wait()
        async with mirror_session_factory() as db:
            if legacy_hash:
                await repo.update_document(
                    db, doc_id, {"summary_text": "legacy revision 2"},
                )
            else:
                await repo.lock_ingestion(db)
                result = await repo.upsert_document_by_unique_fields(db, {
                    **fixture_document.payload, "summary_text": "current revision 2",
                    "last_checked_at": _OBSERVED_AT + timedelta(seconds=1),
                    "raw_data": {"detail_content": "current official revision 2"},
                })
                assert result.action == "updated"
            await db.commit()
        resume.set()

    assert analysis.result() == {"analyzed": 0, "failed": 0, "skipped": 1}
    async with mirror_session_factory() as db:
        row = await db.get(RegulatoryDocument, doc_id)
        assert row.summary_text.endswith("revision 2")
        assert row.ai_summary is row.ai_analysis_status is row.ai_analyzed_at is None


@pytest.mark.asyncio
async def test_competing_analysis_and_read_flag_on_same_content(
    fixture_document, mirror_session_factory, monkeypatch, analysis_redis,
):
    launched = asyncio.Event()
    manual_waiting = asyncio.Event()
    resume = asyncio.Event()
    doc_id = fixture_document.id

    async def model(_messages, **kwargs):
        launched.set()
        await resume.wait()
        return {**_MODEL_RESULT, "summary": "日常任务完成的分析"}

    provider = AsyncMock(side_effect=model)
    monkeypatch.setattr(ai_analysis_service.llm_client, "chat_json", provider)
    transition = model_request_coordination.lease_transition

    async def observe(*args):
        state = await transition(*args)
        if isinstance(state, str) and state.startswith("running:"):
            manual_waiting.set()
        return state

    monkeypatch.setattr(model_request_coordination, "lease_transition", observe)

    async def manual():
        async with mirror_session_factory() as db:
            doc = await db.get(RegulatoryDocument, doc_id)
            return await _manual_analysis(db, doc)

    async def daily():
        async with mirror_session_factory() as db:
            return await ai_analysis_service.analyze_new_documents(
                db, str(fixture_document.payload["channel_id"]),
            )

    async with asyncio.timeout(8), asyncio.TaskGroup() as group:
        first = group.create_task(daily())
        await launched.wait()
        async with mirror_session_factory() as db:
            await repo.update_document(db, doc_id, {"is_read": True, "is_new": False})
            await db.commit()
        second = group.create_task(manual())
        await manual_waiting.wait()
        resume.set()

    assert first.result() == {"analyzed": 1, "failed": 0, "skipped": 0}
    assert second.result() is True
    provider.assert_awaited_once()
    key = await _analysis_key(analysis_redis)
    assert await analysis_redis.get(key) == "ready:analyzed"
    async with mirror_session_factory() as db:
        row = await db.get(RegulatoryDocument, doc_id)
        assert row.ai_analysis_status == "completed"
        assert row.ai_summary == "日常任务完成的分析"
        assert row.is_read and not row.is_new


@pytest.mark.asyncio
async def test_cancelled_analysis_allows_daily_retry_of_legacy_pending(
    fixture_document, mirror_session_factory, monkeypatch, analysis_redis,
):
    doc_id = fixture_document.id
    channel_id = str(fixture_document.payload["channel_id"])
    async with mirror_session_factory() as db:
        await repo.update_document(db, doc_id, {"ai_analysis_status": "pending"})
        await db.commit()

    entered = asyncio.Event()

    async def blocked_model(*args, **kwargs):
        entered.set()
        await asyncio.Event().wait()

    model = AsyncMock(side_effect=blocked_model)
    monkeypatch.setattr(ai_analysis_service.llm_client, "chat_json", model)

    async def daily():
        async with mirror_session_factory() as db:
            return await ai_analysis_service.analyze_new_documents(db, channel_id)

    task = asyncio.create_task(daily())
    try:
        async with asyncio.timeout(8):
            await entered.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    model.side_effect = None
    model.return_value = _MODEL_RESULT
    key = await _analysis_key(analysis_redis)
    assert (await analysis_redis.get(key)).startswith("running:")
    await analysis_redis.pexpire(key, 20)
    assert await daily() == {"analyzed": 1, "failed": 0, "skipped": 0}
    assert await daily() == {"analyzed": 0, "failed": 0, "skipped": 0}
    assert model.await_count == 2


@pytest.mark.asyncio
async def test_stale_retry_after_shared_result_expired_rechecks_database(
    fixture_document, mirror_session_factory, monkeypatch, analysis_redis,
):
    doc_id = fixture_document.id
    provider = AsyncMock(return_value=_MODEL_RESULT)
    monkeypatch.setattr(ai_analysis_service.llm_client, "chat_json", provider)

    async with mirror_session_factory() as stale_db:
        stale_document = await stale_db.get(RegulatoryDocument, doc_id)
        await stale_db.commit()
        async with mirror_session_factory() as writer:
            result = await ai_analysis_service.analyze_documents_by_ids(
                writer, [doc_id],
            )
            assert result == {"analyzed": 1, "failed": 0, "skipped": 0}
        assert stale_document.ai_analysis_status is None
        key = await _analysis_key(analysis_redis)
        await analysis_redis.delete(key)
        assert await _manual_analysis(stale_db, stale_document)

    provider.assert_awaited_once()


@pytest.mark.asyncio
async def test_new_manual_attempt_gets_new_model_result(
    fixture_document, mirror_session_factory, monkeypatch, analysis_redis,
):
    doc_id = fixture_document.id
    provider = AsyncMock(side_effect=[
        _MODEL_RESULT, {**_MODEL_RESULT, "summary": "手动重新分析"},
    ])
    monkeypatch.setattr(ai_analysis_service.llm_client, "chat_json", provider)

    async with mirror_session_factory() as db:
        doc = await db.get(RegulatoryDocument, doc_id)
        assert await _manual_analysis(db, doc)
        first_analysis = doc.ai_analyzed_at
        assert await _manual_analysis(db, doc)
        assert doc.ai_summary == "手动重新分析"
        assert doc.ai_analyzed_at > first_analysis
    assert provider.await_count == 2


@pytest.mark.asyncio
async def test_changed_content_can_start_without_waiting_for_old_analysis(
    fixture_document, mirror_session_factory, monkeypatch, analysis_redis,
):
    doc_id = fixture_document.id
    original_launched = asyncio.Event()
    release_original = asyncio.Event()

    async def model(messages, **kwargs):
        if "old source content" in messages[-1]["content"]:
            original_launched.set()
            await release_original.wait()
            return _MODEL_RESULT
        assert "revised policy text" in messages[-1]["content"]
        return {**_MODEL_RESULT, "summary": "新版法规分析"}

    provider = AsyncMock(side_effect=model)
    monkeypatch.setattr(ai_analysis_service.llm_client, "chat_json", provider)

    async def analyze():
        async with mirror_session_factory() as db:
            return await ai_analysis_service.analyze_documents_by_ids(db, [doc_id])

    async with asyncio.timeout(8), asyncio.TaskGroup() as group:
        original = group.create_task(analyze())
        await original_launched.wait()
        async with mirror_session_factory() as db:
            await repo.update_document(db, doc_id, {
                "raw_data": {"detail_content": "revised policy text"},
            })
            await db.commit()
        assert await analyze() == {"analyzed": 1, "failed": 0, "skipped": 0}
        release_original.set()

    assert original.result() == {"analyzed": 0, "failed": 0, "skipped": 1}
    assert provider.await_count == 2
    async with mirror_session_factory() as db:
        row = await db.get(RegulatoryDocument, doc_id)
        assert row.ai_summary == "新版法规分析"


@pytest.mark.asyncio
@pytest.mark.parametrize("problem", ["redis", "deadline"])
async def test_coordination_without_result_preserves_retryable_analysis(
    fixture_document, mirror_session_factory, monkeypatch, analysis_redis, problem,
):
    async def blocked_model(*args, **kwargs):
        await asyncio.Event().wait()

    provider = AsyncMock(side_effect=blocked_model)
    monkeypatch.setattr(ai_analysis_service.llm_client, "chat_json", provider)
    if problem == "redis":
        redis = AsyncMock()
        redis.eval.side_effect = RedisConnectionError("synthetic redis address")
        monkeypatch.setattr(model_request_coordination, "redis_client", redis)
    else:
        monkeypatch.setattr(model_request_coordination, "_MODEL_TIMEOUT_SECONDS", 1.0)
    doc_id = fixture_document.id

    async with asyncio.timeout(5), mirror_session_factory() as db:
        stats = await ai_analysis_service.analyze_documents_by_ids(db, [doc_id])
        assert stats == {"analyzed": 0, "failed": 0, "skipped": 1}
        doc = await db.get(RegulatoryDocument, doc_id)
        assert doc.ai_analysis_status is doc.ai_analyzed_at is doc.ai_summary is None
    assert provider.await_count == int(problem == "deadline")


@pytest.mark.asyncio
@pytest.mark.usefixtures("local_analysis_requests")
@pytest.mark.parametrize(("error", "reason"), [
    (LLMConfigError("synthetic private diagnostic"), "missing configuration"),
    (LLMRateLimitError("synthetic private diagnostic"), "rate limit"),
    (LLMOutputError("synthetic private diagnostic"), "invalid output"),
    (LLMProviderError("synthetic private diagnostic", status_code=504), "timeout"),
    (
        LLMProviderError("synthetic private diagnostic", status_code=502),
        "provider failure",
    ),
    (TimeoutError("synthetic private diagnostic"), "timeout"),
    (None, "invalid output"),
])
async def test_model_failures_are_bounded_and_do_not_publish_invalid_fields(
    error, reason, fixture_document, mirror_session_factory, monkeypatch, caplog,
):
    model = AsyncMock(
        side_effect=error,
        return_value={**_MODEL_RESULT, "relevance_score": 2},
    )
    monkeypatch.setattr(ai_analysis_service.llm_client, "chat_json", model)

    async with mirror_session_factory() as db:
        doc = await db.get(RegulatoryDocument, fixture_document.id)
        assert not await _manual_analysis(db, doc)
        assert doc.ai_analysis_status == "failed"
        assert doc.ai_summary is doc.ai_key_points is doc.ai_relevance_score is None
    assert reason in caplog.text
    assert "synthetic private diagnostic" not in caplog.text
    model.assert_awaited_once()


@pytest.mark.asyncio
async def test_backfill_skips_old_source_and_clears_analysis_for_new_summary(
    fixture_document, mirror_session_factory, monkeypatch,
):
    doc_id = fixture_document.id
    site_code = fixture_document.payload["document_id"]
    entered = asyncio.Event()
    resume = asyncio.Event()

    async def summary(**kwargs):
        assert kwargs["raw_data"]["detail_content"] == "old source content"
        entered.set()
        await resume.wait()
        return "旧版本内容的摘要"

    monkeypatch.setattr(summary_backfill_service, "generate_short_summary", summary)
    async with mirror_session_factory() as db:
        await repo.update_document(db, doc_id, {
            "source_site_code": site_code, "content_hash": "existing-delivery-version",
        })
        await db.commit()

    async def backfill():
        async with mirror_session_factory(expire_on_commit=True) as db:
            return await summary_backfill_service.backfill_document_summaries(
                db, source_site_codes=[site_code],
            )

    async with asyncio.timeout(8), asyncio.TaskGroup() as group:
        job = group.create_task(backfill())
        await entered.wait()
        async with mirror_session_factory() as db:
            await repo.update_document(db, doc_id, {
                "summary_text": "new source summary",
                "raw_data": {"detail_content": "new source content"},
                "ai_summary": "当前版本的分析",
                "ai_analysis_status": "completed",
                "ai_analyzed_at": _OBSERVED_AT,
            })
            await db.commit()
        resume.set()

    assert job.result().model_dump(exclude_defaults=True) == {
        "checked": 1, "updated": 0, "unchanged": 0, "skipped": 1,
    }
    async with mirror_session_factory() as db:
        row = await db.get(RegulatoryDocument, doc_id)
        assert row.summary_text == "new source summary"
        assert row.ai_summary == "当前版本的分析"

    monkeypatch.setattr(
        summary_backfill_service, "generate_short_summary",
        AsyncMock(return_value="新版内容的回填摘要"),
    )
    current_result = await backfill()
    assert current_result.model_dump(exclude_defaults=True) == {
        "checked": 1, "updated": 1, "unchanged": 0, "skipped": 0,
    }
    async with mirror_session_factory() as db:
        row = await db.get(RegulatoryDocument, doc_id)
        assert row.summary_text == "新版内容的回填摘要"
        assert row.content_hash == "existing-delivery-version"
        assert row.ai_summary is row.ai_analysis_status is row.ai_analyzed_at is None
