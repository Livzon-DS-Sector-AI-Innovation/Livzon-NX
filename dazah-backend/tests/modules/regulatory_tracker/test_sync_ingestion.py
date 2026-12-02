"""Transaction and concurrency coverage for regulatory tracker ingestion."""

from __future__ import annotations

import asyncio
import json
from contextvars import ContextVar
from dataclasses import replace
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.regulatory_tracker import repository as repo
from app.modules.regulatory_tracker import scheduled
from app.modules.regulatory_tracker.crawler.adapters import domestic
from app.modules.regulatory_tracker.crawler.types import (
    CDE_BACKFILL_LISTING_TIMEOUT_SECONDS,
    BaseRegulationCrawlerAdapter,
    CdeListingOptions,
    CrawledRegulationRecord,
    EmptyRegulationCrawlerAdapter,
    SiteListing,
    SiteListingError,
    SiteListingIssue,
)
from app.modules.regulatory_tracker.models import (
    DataChannel,
    DataSource,
    RegulatoryDocument,
    SyncJob,
)
from app.modules.regulatory_tracker.services import (
    ai_analysis_service,
    manual_sync_service,
    site_target_service,
    sync_service,
    tracker_sync_service,
)
from app.modules.regulatory_tracker.services.filter_service import filter_record


@pytest.fixture
def source_codes(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    stamp = uuid4().hex
    source_codes = {code: f"TEST_SYNC_{stamp}_{code}" for code in ("cde", "ema")}
    registry = {code: tracker_sync_service.SITE_REGISTRY[code] for code in source_codes}
    specs = {
        code: replace(
            site_target_service.DEFAULT_SITE_TARGET_SPECS[code], source_code=source,
        )
        for code, source in source_codes.items()
    }
    monkeypatch.setattr(tracker_sync_service, "SITE_REGISTRY", registry)
    monkeypatch.setattr(site_target_service, "SITE_REGISTRY", registry)
    monkeypatch.setattr(site_target_service, "DEFAULT_SITE_TARGET_SPECS", specs)
    monkeypatch.setattr(
        tracker_sync_service.filter_service, "filter_record",
        lambda *_args, **_kwargs: (True, "fixture"),
    )
    monkeypatch.setattr(
        tracker_sync_service, "generate_short_summary",
        AsyncMock(return_value="合成摘要"),
    )
    return source_codes


def _record(
    site: str, document_id: str, *, title: str = "Synthetic regulation",
    url_suffix: str = "1", status: str = "valid",
) -> CrawledRegulationRecord:
    return CrawledRegulationRecord(
        source_site=site, document_id=document_id, title=title,
        original_url=f"https://example.invalid/{site}/{url_suffix}",
        publish_date=date(2026, 7, 14), raw_data={"status_text": status},
    )


class _Adapter(BaseRegulationCrawlerAdapter):
    def __init__(
        self,
        records: list[CrawledRegulationRecord],
        issue: SiteListingIssue | None = None,
    ) -> None:
        self.records = records
        self.issue = issue

    async def fetch_recent_documents(self) -> SiteListing:
        return SiteListing(self.records, self.issue)


def _bind_manual_worker(monkeypatch, session_factory):
    transition = AsyncMock(return_value=True)
    monkeypatch.setattr(manual_sync_service, "_transition", transition)
    monkeypatch.setattr(manual_sync_service, "async_session_factory", session_factory)

    async def run():
        await manual_sync_service._run_manual_sync("fixture", 2)
        action, _token, expected, status, payload, error = transition.await_args.args
        assert (action, expected, status) == ("finish", "running", "completed")
        assert error == ""
        return json.loads(payload)

    return run


@pytest.mark.asyncio
async def test_parallel_site_collection_uses_one_writer(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch,
    source_codes: dict[str, str],
) -> None:
    both_sites = asyncio.Barrier(2)

    class ConcurrentAdapter(_Adapter):
        async def fetch_recent_documents(self) -> SiteListing:
            assert not db_session.in_transaction()
            await both_sites.wait()
            return SiteListing(self.records)

    monkeypatch.setattr(
        tracker_sync_service, "create_site_adapter",
        lambda code: ConcurrentAdapter([_record(code, source_codes[code])]),
    )
    actual_upsert = repo.upsert_document_by_unique_fields
    writing = False

    async def observed_upsert(db, data):
        nonlocal writing
        assert not writing
        writing = True
        try:
            await asyncio.sleep(0)
            return await actual_upsert(db, data)
        finally:
            writing = False

    monkeypatch.setattr(repo, "upsert_document_by_unique_fields", observed_upsert)
    service = tracker_sync_service.TrackerSyncService(db_session)
    async with asyncio.timeout(8):
        result = await service.run_all_sites()
    assert result["totals"]["inserted"] == 2
    assert [site["error"] for site in result["sites"]] == [None, None]
    assert len(set(result["changed_document_ids"])) == 2


@pytest.mark.asyncio
async def test_site_write_failure_rolls_back_its_batch(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch,
    source_codes: dict[str, str],
) -> None:
    good_id = source_codes["ema"]
    rolled_back_id = source_codes["cde"]
    bad_id = f"{rolled_back_id}_bad"
    records = {
        "cde": [
            _record("cde", rolled_back_id),
            _record("cde", bad_id, title="Invalid status", status="x" * 101),
        ],
        "ema": [_record("ema", good_id)],
    }
    monkeypatch.setattr(
        tracker_sync_service, "create_site_adapter",
        lambda code: _Adapter(records[code]),
    )
    result = await tracker_sync_service.TrackerSyncService(db_session).run_all_sites()
    by_code = {site["site_code"]: site for site in result["sites"]}
    assert result["status"] == "partial"
    assert by_code["cde"]["status"] == "failed"
    assert by_code["cde"]["error"] == "站点入库失败"
    assert by_code["cde"]["totals"]["inserted"] == 0
    assert by_code["ema"]["error"] is None
    assert by_code["ema"]["status"] == "completed"
    rows = (
        await db_session.scalars(select(RegulatoryDocument).where(
            RegulatoryDocument.document_id.in_([good_id, rolled_back_id, bad_id]),
        ))
    ).all()
    row, = rows
    assert row.document_id == good_id
    assert result["changed_document_ids"] == [str(row.id)]
    assert result["totals"]["inserted"] == 1


@pytest.mark.asyncio
@pytest.mark.usefixtures("source_codes")
@pytest.mark.parametrize(
    ("cde", "ema", "expected", "error"),
    [
        ("completed", "skipped", "completed", None),
        ("completed", "failed", "partial", None),
        ("partial", "failed", "partial", None),
        ("failed", "skipped", "failed", "所有已接入的法规站点均未能完成同步"),
        ("skipped", "skipped", "failed", "没有已接入的法规站点"),
    ],
)
async def test_zero_record_sites_keep_their_distinct_outcomes(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch,
    cde: str, ema: str, expected: str, error: str | None,
) -> None:
    class Placeholder(EmptyRegulationCrawlerAdapter):
        async def fetch_recent_documents(self) -> SiteListing:
            pytest.fail("placeholder adapters must not make listing requests")

    adapters = {
        "completed": _Adapter([]),
        "partial": _Adapter([], SiteListingIssue.HTTP_ERROR),
        "failed": _Adapter([]),
        "skipped": Placeholder(),
    }
    requested = {"cde": cde, "ema": ema}
    monkeypatch.setattr(
        tracker_sync_service, "create_site_adapter",
        lambda code: adapters[requested[code]],
    )
    fetch_site_observation = tracker_sync_service.fetch_site_observation

    async def fetch(code, adapter, **kwargs):
        if requested[code] == "failed":
            raise SiteListingError(SiteListingIssue.RATE_LIMIT)
        return await fetch_site_observation(code, adapter, **kwargs)

    monkeypatch.setattr(tracker_sync_service, "fetch_site_observation", fetch)
    result = await tracker_sync_service.TrackerSyncService(db_session).run_all_sites()

    assert (result["status"], result["error"]) == (expected, error)
    assert {site["site_code"]: site["status"] for site in result["sites"]} == requested
    assert set(result["totals"].values()) == {0}
    assert result["changed_document_ids"] == []


@pytest.mark.asyncio
async def test_cancelled_write_rolls_back_all_sites_before_scheduler_can_commit(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch,
    source_codes: dict[str, str],
) -> None:
    monkeypatch.setattr(
        tracker_sync_service, "create_site_adapter",
        lambda code: _Adapter([_record(code, source_codes[code])]),
    )
    actual_upsert = repo.upsert_document_by_unique_fields
    blocked = asyncio.Event()

    async def block_second_site(db, data):
        if data["source_site_code"] == "ema":
            blocked.set()
            await asyncio.Event().wait()
        return await actual_upsert(db, data)

    monkeypatch.setattr(repo, "upsert_document_by_unique_fields", block_second_site)
    task = asyncio.create_task(
        scheduled.RegulatoryTrackerNightlySyncGenerator().execute_one(db_session, True)
    )
    try:
        async with asyncio.timeout(8):
            await blocked.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    assert not db_session.in_transaction()
    await db_session.commit()
    found = await db_session.scalars(select(DataSource.code).where(
        DataSource.code.in_(source_codes.values()),
    ))
    assert found.all() == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "stable_id", [True, False], ids=["database-key", "business-key"],
)
async def test_manual_and_nightly_writes_share_bootstrap_and_deduplication(
    stable_id: bool, mirror_session_factory, monkeypatch: pytest.MonkeyPatch,
    source_codes: dict[str, str],
) -> None:
    run = ContextVar[str]("ingestion_test_run")
    ready = asyncio.Barrier(2)
    manual_started = asyncio.Event()
    manual_writing = asyncio.Event()
    nightly_waiting_for_lock = asyncio.Event()
    nightly_committed = asyncio.Event()
    doc_id = source_codes["ema"]

    class OverlappingAdapter(_Adapter):
        async def fetch_recent_documents(self) -> SiteListing:
            if run.get() == "manual":
                manual_started.set()
            await ready.wait()
            if run.get() == "nightly":
                await manual_writing.wait()
            return SiteListing(self.records)

    def adapter(site: str) -> _Adapter:
        if site != "ema":
            return _Adapter([])
        nightly = run.get() == "nightly"
        identity = f"{doc_id}_nightly" if nightly and not stable_id else doc_id
        suffix = "2" if nightly and not stable_id else "1"
        return OverlappingAdapter([_record(
            site, identity, title=f"Synthetic regulation {doc_id}", url_suffix=suffix,
        )])

    actual_lock = repo.lock_ingestion
    actual_upsert = repo.upsert_document_by_unique_fields
    actual_ingest = sync_service.ingest_all_sites
    manual_worker = _bind_manual_worker(monkeypatch, mirror_session_factory)
    nightly_result = {}

    async def observe_lock(db):
        if run.get() == "nightly":
            nightly_waiting_for_lock.set()
        await actual_lock(db)

    async def hold_manual_write(db, data):
        if run.get() == "manual":
            manual_writing.set()
            await nightly_waiting_for_lock.wait()
        return await actual_upsert(db, data)

    async def analyze_manual(_db, ids):
        assert len(ids) == 1
        await nightly_committed.wait()
        return {"analyzed": 1, "failed": 0, "skipped": 0}

    async def nightly_sync(db, **kwargs):
        nightly_result.update(await actual_ingest(db, **kwargs))
        nightly_committed.set()
        return nightly_result

    monkeypatch.setattr(tracker_sync_service, "create_site_adapter", adapter)
    monkeypatch.setattr(repo, "lock_ingestion", observe_lock)
    monkeypatch.setattr(repo, "upsert_document_by_unique_fields", hold_manual_write)
    monkeypatch.setattr(manual_sync_service, "analyze_documents_by_ids", analyze_manual)
    monkeypatch.setattr(scheduled, "ingest_all_sites", nightly_sync)

    async def manual():
        run.set("manual")
        return await manual_worker()

    async def nightly():
        await manual_started.wait()
        run.set("nightly")
        async with mirror_session_factory() as db:
            generator = scheduled.RegulatoryTrackerNightlySyncGenerator()
            await generator.execute_one(db, True)

    try:
        async with asyncio.timeout(8), asyncio.TaskGroup() as group:
            manual_task = group.create_task(manual())
            group.create_task(nightly())
        manual_result = manual_task.result()
        assert manual_result["bootstrap"]["created_sources"] == 2
        assert manual_result["bootstrap"]["created_channels"] == 2
        assert manual_result["totals"]["inserted"] == 1
        assert manual_result["analysis"]["analyzed"] == 1
        assert nightly_result["bootstrap"]["created_sources"] == 0
        assert nightly_result["bootstrap"]["created_channels"] == 0
        assert nightly_result["totals"]["inserted"] == 0
        # The EMA redirect and derived external ID still refer to the same revision.
        assert nightly_result["totals"]["unchanged"] == 1
        async with mirror_session_factory() as db:
            rows = (await db.scalars(
                select(RegulatoryDocument).join(DataSource).where(
                    DataSource.code.in_(source_codes.values()),
                ),
            )).all()
            row, = rows
            assert row.document_id == (doc_id if stable_id else f"{doc_id}_nightly")
            assert [str(row.id)] == manual_result["changed_document_ids"]
    finally:
        async with mirror_session_factory() as db:
            await db.execute(
                delete(DataSource).where(DataSource.code.in_(source_codes.values())),
            )
            await db.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize("seed_documents", [False, True], ids=["source", "documents"])
async def test_seeders_lock_before_checking_existing_rows(
    seed_documents: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts import seed_regulatory_documents, seed_regulatory_tracker

    session = AsyncMock()
    session.__aenter__.return_value = session
    if seed_documents:
        script = seed_regulatory_documents
        seed = script.seed_regulatory_documents
        monkeypatch.setattr(script, "__file__", str(tmp_path / "scripts" / "seed.py"))
        seed_dir = tmp_path / "seed"
        seed_dir.mkdir()
        (seed_dir / "cde_guidelines.json").write_text(json.dumps({
            "source_id": str(uuid4()), "channel_id": str(uuid4()), "documents": [],
        }), encoding="utf-8")
        session.execute.return_value = Mock(scalar_one_or_none=Mock(return_value=None))
    else:
        script = seed_regulatory_tracker
        seed = script.seed_regulatory_tracker
        session.execute.return_value = Mock(
            scalar_one_or_none=Mock(return_value=object()),
        )

    lock = AsyncMock(side_effect=lambda _db: session.execute.assert_not_awaited())
    monkeypatch.setattr(repo, "lock_ingestion", lock)
    monkeypatch.setattr(script, "async_session_factory", lambda: session)
    await seed()
    lock.assert_awaited_once_with(session)
    session.execute.assert_awaited_once()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("single_site", [False, True], ids=["manual", "single-site"])
async def test_unchanged_sync_does_not_analyze_the_backlog(
    mirror_session_factory, monkeypatch: pytest.MonkeyPatch,
    source_codes: dict[str, str], single_site: bool,
) -> None:
    manual_worker = _bind_manual_worker(monkeypatch, mirror_session_factory)

    async def run(db, source, channel):
        if single_site:
            logical_source = DataSource(id=source.id, code="CDE", name=source.name)
            return await sync_service.run_sync_job(db, logical_source, channel, "test")
        return await manual_worker()

    def adapter(code: str) -> _Adapter:
        records = [_record(code, source_codes[code])] if code == "cde" else []
        return _Adapter(records)

    monkeypatch.setattr(tracker_sync_service, "create_site_adapter", adapter)
    model = AsyncMock(return_value={
        "summary": "合成法规分析",
        "key_points": ["合成要点"],
        "relevance_score": 0.8,
    })
    monkeypatch.setattr(ai_analysis_service.llm_client, "chat_json", model)
    try:
        async with mirror_session_factory() as db:
            targets = await site_target_service.ensure_default_site_targets(db)
            source, channel = targets.site_targets["cde"]
            await db.commit()
            first = await run(db, source, channel)
            assert first["analysis"]["analyzed"] == 1
            model.assert_awaited_once()
            own = await db.scalar(select(RegulatoryDocument).where(
                RegulatoryDocument.source_id == source.id,
                RegulatoryDocument.document_id == source_codes["cde"],
            ))
            assert own is not None and own.ai_analysis_status == "completed"

            other_source, other_channel = targets.site_targets["ema"]
            other = await repo.upsert_document_by_unique_fields(db, {
                "source_id": other_source.id,
                "channel_id": other_channel.id,
                "document_id": source_codes["ema"],
                "title": "另一站点待分析法规",
                "original_url": "https://example.invalid/ema/pending",
                "source_site_code": "ema",
            })
            other_id = other.document.id
            await db.commit()

            model.reset_mock()
            replay = await run(db, source, channel)
            totals = replay if single_site else replay["totals"]
            assert totals["accepted"] == totals["unchanged"] == 1
            model.assert_not_awaited()
            assert replay["analysis"] == {"analyzed": 0, "failed": 0, "skipped": 0}
            await db.refresh(other.document)
            assert other.document.ai_analyzed_at is None

            batch = await ai_analysis_service.analyze_new_documents(
                db, channel_id=str(other_channel.id), limit=1,
            )
            model.assert_awaited_once()
            assert batch["analyzed"] == 1
            processed = await db.get(
                RegulatoryDocument, other_id, populate_existing=True,
            )
            assert processed is not None and processed.ai_analysis_status == "completed"
    finally:
        async with mirror_session_factory() as db:
            await db.execute(
                delete(DataSource).where(DataSource.code.in_(source_codes.values())),
            )
            await db.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize("issue", [None, SiteListingIssue.RATE_LIMIT])
async def test_single_site_backfill_records_job_after_ingestion_commit(
    mirror_session_factory, monkeypatch: pytest.MonkeyPatch,
    source_codes: dict[str, str], issue: SiteListingIssue | None,
) -> None:
    source_code = source_codes["cde"]
    monkeypatch.setattr(
        tracker_sync_service, "create_site_adapter",
        lambda code: _Adapter([_record(code, source_code)], issue),
    )
    analyze = AsyncMock(return_value={"analyzed": 1, "failed": 0, "skipped": 0})
    monkeypatch.setattr(sync_service, "analyze_documents_by_ids", analyze)
    try:
        async with mirror_session_factory() as db:
            bootstrap = await site_target_service.ensure_default_site_targets(db)
            source, channel = bootstrap.site_targets["cde"]
            await db.commit()
        # Use the script's logical registry key with an isolated source ID.
        script_source = DataSource(id=source.id, code="CDE", name=source.name)
        async with mirror_session_factory(expire_on_commit=True) as db:
            result = await sync_service.run_sync_job(db, script_source, channel, "test")
            job = await db.scalar(select(SyncJob).where(SyncJob.source_id == source.id))
            assert job is not None
            assert result["job_id"] == str(job.id)
            assert result["status"] == job.status == ("failed" if issue else "success")
            assert result["error"] == job.error_message == (
                issue.partial_message if issue else None
            )
            assert result["inserted"] == job.new_count == 1
            analyze.assert_awaited_once()
    finally:
        async with mirror_session_factory() as db:
            await db.execute(
                delete(DataSource).where(DataSource.code.in_(source_codes.values())),
            )
            await db.commit()


@pytest.mark.asyncio
async def test_cde_script_range_persists_old_record_and_reports_partial_completion(
    mirror_session_factory, monkeypatch: pytest.MonkeyPatch,
    source_codes: dict[str, str],
) -> None:
    normalized = domestic.CdeDomesticGuidelineAdapter.normalize_record
    calls: list[tuple[int, int | None, bool, float | None]] = []
    record_id = uuid4().hex

    class FixtureBrowser:
        normalize_record = staticmethod(normalized)

        def __init__(self, *, headless: bool) -> None:
            self.headless = headless

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def sync_pages(self, *, start_page, end_page, timeout_seconds):
            calls.append((start_page, end_page, self.headless, timeout_seconds))
            assert not db.in_transaction()
            async with mirror_session_factory() as observer:
                running = await observer.scalar(select(SyncJob).where(
                    SyncJob.source_id == source_id, SyncJob.status == "running",
                ))
                assert running is not None and running.status == "running"
            return [
                {
                    "page_num": 4,
                    "success": True,
                    "records": [{
                        "zdyzIdCODE": record_id,
                        "issueDate": "20200101",
                        "title": "化学原料药质量控制指导原则",
                    }],
                },
                {"page_num": 5, "success": False, "issue": SiteListingIssue.TIMEOUT},
            ]

    monkeypatch.setattr(domestic, "CdeDomesticGuidelineAdapter", FixtureBrowser)
    monkeypatch.setattr(
        tracker_sync_service.filter_service, "filter_record", filter_record,
    )
    analyze = AsyncMock(return_value={"analyzed": 1, "failed": 0, "skipped": 0})
    monkeypatch.setattr(sync_service, "analyze_documents_by_ids", analyze)
    try:
        async with mirror_session_factory() as db:
            bootstrap = await site_target_service.ensure_default_site_targets(db)
            source, channel = bootstrap.site_targets["cde"]
            source_id, channel_id = source.id, channel.id
            source_name = source.name
            await db.commit()
        async with mirror_session_factory(expire_on_commit=True) as db:
            script_source = DataSource(id=source_id, code="CDE", name=source_name)
            script_channel = await db.get(DataChannel, channel_id)
            assert script_channel is not None
            result = await sync_service.run_sync_job(
                db, script_source, script_channel, "backfill",
                cde_options=CdeListingOptions(start_page=4, headless=False),
            )
            row = await db.scalar(select(RegulatoryDocument).where(
                RegulatoryDocument.source_id == source_id,
                RegulatoryDocument.document_id == record_id,
            ))
            assert row is not None
            assert row.publish_date == date(2020, 1, 1)
            assert result["checked"] == result["accepted"] == result["inserted"] == 1
            assert result["status"] == "failed"
            assert result["error"] == SiteListingIssue.TIMEOUT.partial_message
            analyze.assert_awaited_once_with(db, [row.id])
        async with mirror_session_factory(expire_on_commit=True) as db:
            script_channel = await db.get(DataChannel, channel_id)
            assert script_channel is not None
            replay = await sync_service.run_sync_job(
                db, script_source, script_channel, "backfill",
                cde_options=CdeListingOptions(start_page=4, headless=False),
            )
            assert replay["unchanged"] == 1
            assert replay["analysis"] == {"analyzed": 0, "failed": 0, "skipped": 0}
        assert calls == [(4, None, False, CDE_BACKFILL_LISTING_TIMEOUT_SECONDS)] * 2
        assert analyze.await_count == 1
    finally:
        async with mirror_session_factory() as db:
            await db.execute(
                delete(DataSource).where(DataSource.code.in_(source_codes.values())),
            )
            await db.commit()


@pytest.mark.asyncio
async def test_cancelled_script_marks_published_sync_job_failed(
    mirror_session_factory, monkeypatch: pytest.MonkeyPatch,
    source_codes: dict[str, str],
) -> None:
    crawling = asyncio.Event()

    async def blocking_site(*_args, **_kwargs):
        crawling.set()
        await asyncio.Future()

    monkeypatch.setattr(
        tracker_sync_service.TrackerSyncService, "run_site", blocking_site,
    )
    try:
        async with mirror_session_factory() as db:
            bootstrap = await site_target_service.ensure_default_site_targets(db)
            source, channel = bootstrap.site_targets["cde"]
            await db.commit()
            script_source = DataSource(id=source.id, code="CDE", name=source.name)
            task = asyncio.create_task(
                sync_service.run_sync_job(db, script_source, channel, "test"),
            )
            async with asyncio.timeout(3):
                await crawling.wait()
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            job = await db.scalar(select(SyncJob).where(SyncJob.source_id == source.id))
            assert job is not None and job.status == "failed"
            assert job.finished_at is not None and job.new_count == 0
            assert job.error_message == "法规同步任务已中断"
    finally:
        async with mirror_session_factory() as db:
            await db.execute(
                delete(DataSource).where(DataSource.code.in_(source_codes.values())),
            )
            await db.commit()
