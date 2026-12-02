"""Verify the regulation crawler's summary lookup against PostgreSQL."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import date
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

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
    summary_backfill_service,
    tracker_sync_service,
)

_TITLE = "Synthetic fixture regulation"
_URL = "https://example.invalid/regulation"
_SOURCE = "合成正文记录了证书的适用范围与有效期限。"
_SUMMARY = "证书适用范围和期限说明。"
_VERSION = "old-delivery-version"


@pytest.fixture
async def summary_target(
    mirror_session_factory, monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[tuple[DataSource, DataChannel]]:
    code = f"SUMMARY_TEST_{uuid4().hex[:28]}"
    async with mirror_session_factory() as db:
        source = await repo.create_data_source(db, {"code": code, "name": code})
        channel = await repo.create_data_channel(db, {
            "source_id": source.id, "code": "fixture", "name": "Fixture",
            "list_url": "https://example.invalid/list", "adapter_name": "fixture",
        })
        await db.commit()
    monkeypatch.setattr(
        tracker_sync_service.filter_service, "filter_record",
        lambda *args, **kwargs: (True, "fixture"),
    )
    try:
        yield source, channel
    finally:
        async with mirror_session_factory() as db:
            await db.execute(delete(DataSource).where(DataSource.id == source.id))
            await db.commit()


async def _seed_document(
    db: AsyncSession, source: DataSource, channel: DataChannel, **fields: object,
) -> RegulatoryDocument:
    document = await repo.create_document(db, {
        "source_id": source.id,
        "channel_id": channel.id,
        "source_site_code": "ema",
        "document_id": "fixture",
        "title": _TITLE,
        "source_url": _URL,
        "original_url": _URL,
        "raw_data": {"detail_content": _SOURCE},
        "summary_text": _SUMMARY,
        "content_hash": _VERSION,
        **fields,
    })
    await db.commit()
    return document


def _stub_crawl(
    monkeypatch: pytest.MonkeyPatch, *, document_id: str = "fixture",
    publish_date: date | None = None, title: str = _TITLE,
) -> None:
    class Adapter(BaseRegulationCrawlerAdapter):
        async def fetch_recent_documents(self) -> SiteListing:
            return SiteListing([CrawledRegulationRecord(
                source_site="ema", document_id=document_id, title=title,
                original_url="https://example.invalid/regulation-redirect",
                publish_date=publish_date, raw_data={"detail_content": _SOURCE},
            )])

    monkeypatch.setattr(
        tracker_sync_service, "create_site_adapter", lambda _code: Adapter(),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("match", ["business", "deleted-stable-id"])
async def test_equivalent_source_reuses_summary_for_both_identity_paths(
    summary_target, mirror_session_factory, monkeypatch: pytest.MonkeyPatch, match: str,
) -> None:
    source, channel = summary_target
    deleted = match == "deleted-stable-id"
    incoming_id = "fixture" if deleted else "redirect-derived-id"
    _stub_crawl(monkeypatch, document_id=incoming_id)
    generate = AsyncMock(return_value="摘要不应重新生成")
    monkeypatch.setattr(tracker_sync_service, "generate_short_summary", generate)
    async with mirror_session_factory() as db:
        document = await _seed_document(db, source, channel, is_deleted=deleted)
        service = tracker_sync_service.TrackerSyncService(db)
        result = await service.run_site(
            "ema", source_id=source.id, channel_id=channel.id,
        )
        await db.commit()

        assert result["totals"]["unchanged"] == 1
        assert result["changed_document_ids"] == []
        assert document.document_id == incoming_id
        assert document.summary_text == _SUMMARY
        assert document.content_hash == _VERSION
        assert not document.is_deleted
    generate.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("saved", [None, "  ", "系统已完成抓取整理"])
async def test_missing_or_placeholder_summary_is_generated_once(
    summary_target, mirror_session_factory, monkeypatch: pytest.MonkeyPatch,
    saved: str | None,
) -> None:
    source, channel = summary_target
    _stub_crawl(monkeypatch)
    lookup = repo.list_crawl_document_matches
    lookups: list[AsyncSession] = []

    async def track_lookup(db, *args, **kwargs):
        lookups.append(db)
        return await lookup(db, *args, **kwargs)

    async def model(**kwargs):
        assert lookups and all(not db.in_transaction() for db in lookups)
        return _SUMMARY

    generate = AsyncMock(side_effect=model)
    monkeypatch.setattr(repo, "list_crawl_document_matches", track_lookup)
    monkeypatch.setattr(tracker_sync_service, "generate_short_summary", generate)
    async with mirror_session_factory() as db:
        document = await _seed_document(db, source, channel, summary_text=saved)
        service = tracker_sync_service.TrackerSyncService(db)
        result = await service.run_site(
            "ema", source_id=source.id, channel_id=channel.id,
        )
        await db.commit()
        assert result["changed_document_ids"] == [str(document.id)]
        assert document.summary_text == _SUMMARY and document.content_hash == _VERSION
        again = await service.run_site(
            "ema", source_id=source.id, channel_id=channel.id,
        )
        await db.commit()
        assert again["totals"]["unchanged"] == 1

    assert len(lookups) == 2
    generate.assert_awaited_once()


@pytest.mark.asyncio
async def test_not_reusing_an_old_summary_if_preflight_match_is_removed(
    summary_target, mirror_session_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    source, channel = summary_target
    _stub_crawl(monkeypatch)
    generate = AsyncMock(return_value="模型不应调用")
    monkeypatch.setattr(tracker_sync_service, "generate_short_summary", generate)
    lookup = tracker_sync_service.TrackerSyncService._summary_reuse
    reached = asyncio.Event()
    proceed = asyncio.Event()

    async def pause_after_lookup(service, batch, ids):
        reusable = await lookup(service, batch, ids)
        assert reusable == {0}
        reached.set()
        await proceed.wait()
        return reusable

    monkeypatch.setattr(
        tracker_sync_service.TrackerSyncService, "_summary_reuse", pause_after_lookup,
    )

    async def crawl():
        async with mirror_session_factory() as db:
            service = tracker_sync_service.TrackerSyncService(db)
            result = await service.run_site(
                "ema", source_id=source.id, channel_id=channel.id,
            )
            await db.commit()
            return result

    async with mirror_session_factory() as db:
        document = await _seed_document(db, source, channel)
        old_id = document.id
    async with asyncio.timeout(8), asyncio.TaskGroup() as group:
        attempt = group.create_task(crawl())
        await reached.wait()
        async with mirror_session_factory() as db:
            await db.execute(delete(RegulatoryDocument).where(
                RegulatoryDocument.id == old_id,
            ))
            await db.commit()
        proceed.set()

    assert attempt.result()["totals"]["inserted"] == 1
    new_id = UUID(attempt.result()["changed_document_ids"][0])
    async with mirror_session_factory() as db:
        replacement = await db.get(RegulatoryDocument, new_id)
        assert replacement is not None and replacement.id != old_id
        assert replacement.summary_text and replacement.summary_text != _SUMMARY
        assert replacement.raw_data["detail_content"] == _SOURCE
    generate.assert_not_awaited()


@pytest.mark.asyncio
async def test_explicit_backfill_can_replace_existing_summary(
    summary_target, mirror_session_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    source, channel = summary_target
    regenerate = AsyncMock(return_value="修订后的展示摘要。")
    monkeypatch.setattr(summary_backfill_service, "generate_short_summary", regenerate)
    async with mirror_session_factory() as db:
        document = await _seed_document(
            db, source, channel, source_site_code=source.code,
        )
        stats = await summary_backfill_service.backfill_document_summaries(
            db, source_site_codes=[source.code],
        )
        assert stats.updated == 1
        assert document.summary_text == "修订后的展示摘要。"
        assert document.content_hash == _VERSION
    regenerate.assert_awaited_once()
