"""Backfill existing regulatory tracker summaries to Chinese display text."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import batched
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.regulatory_tracker import repository as repo
from app.modules.regulatory_tracker.crawler.types import CrawledRegulationRecord
from app.modules.regulatory_tracker.schemas.tracker_page import (
    TrackerSummaryBackfillCursor,
    TrackerSummaryBackfillResult,
)
from app.modules.regulatory_tracker.services.content_summary_service import (
    fetch_detail_payload,
    generate_short_summary,
)
from app.modules.regulatory_tracker.services.tracker_sync_service import (
    TrackerSyncService,
)

_CHUNK_SIZE = 20
SUMMARY_BACKFILL_TIMEOUT_SECONDS = 30 * 60
# Leave time for the last prepared chunk to acquire locks and commit.
_PREPARATION_SECONDS = SUMMARY_BACKFILL_TIMEOUT_SECONDS - 60
_DEFAULT_SITES = ("fda", "ema", "edqm", "eurlex", "ich", "who")


@dataclass(frozen=True, slots=True)
class _Snapshot:
    cursor: TrackerSummaryBackfillCursor
    source_document_id: str
    version: repo.DocumentContentVersion
    content: dict[str, Any]


async def _read_snapshots(
    db: AsyncSession,
    source_site_codes: Sequence[str],
    cursor: TrackerSummaryBackfillCursor | None,
    limit: int,
) -> list[_Snapshot]:
    after = None
    if cursor is not None:
        after = (cursor.publish_date, cursor.created_at, cursor.document_id)
    documents = await repo.list_documents_for_summary_backfill(
        db, site_codes=source_site_codes, after=after, limit=limit,
    )
    snapshots = [
        _Snapshot(
            cursor=TrackerSummaryBackfillCursor(
                publish_date=row.publish_date,
                created_at=row.created_at,
                document_id=row.id,
            ),
            source_document_id=row.document_id,
            version=repo.document_content_version(row),
            content=repo.document_content_fields(row),
        )
        for row in documents
    ]
    await db.commit()
    return snapshots


async def _prepare_update(snapshot: _Snapshot) -> dict[str, Any]:
    content = snapshot.content
    raw_data = dict(content["raw_data"] or {})
    if not raw_data.get("detail_content") and content["source_url"]:
        detail_payload = await fetch_detail_payload(
            content["source_url"],
            fallback_title=content["title"],
        )
        if detail_payload:
            raw_data.update(
                (key, value)
                for key, value in detail_payload.items()
                if not raw_data.get(key)
            )

    derived_summary = await generate_short_summary(
        title=content["title"],
        raw_data=raw_data,
        existing_summary=content["summary_text"],
    )
    if not derived_summary:
        derived_summary = TrackerSyncService._derive_summary_text(
            CrawledRegulationRecord(
                source_site=content["source_site_code"] or "",
                document_id=snapshot.source_document_id,
                title=content["title"],
                original_url=content["source_url"] or content["original_url"] or "",
                publish_date=content["publish_date"],
                effective_date=content["effective_date"],
                version=content["version_text"] or "",
                summary=content["summary_text"],
                raw_data=raw_data,
            ),
            raw_data,
            content["source_site_name"] or content["source_site_code"] or "",
        )

    update_data: dict[str, Any] = {}
    if derived_summary and derived_summary != content["summary_text"]:
        update_data["summary_text"] = derived_summary
    if raw_data != (content["raw_data"] or {}):
        update_data["raw_data"] = raw_data
    return update_data


async def _write_chunk(
    db: AsyncSession,
    updates: list[tuple[UUID, repo.DocumentContentVersion, dict[str, Any]]],
) -> int:
    if not updates:
        return 0
    saved = 0
    try:
        await repo.lock_ingestion(db)
        for doc_id, version, update_data in updates:
            row = await repo.update_document(
                db,
                doc_id,
                update_data,
                content_version=version,
                reset_analysis=True,
            )
            saved += row is not None
        await db.commit()
    except (Exception, asyncio.CancelledError):
        await db.rollback()
        raise
    return saved


async def backfill_document_summaries(
    db: AsyncSession,
    *,
    limit: int = 200,
    cursor: TrackerSummaryBackfillCursor | None = None,
    source_site_codes: Sequence[str] | None = None,
) -> TrackerSummaryBackfillResult:
    """Commit prepared chunks and return the position of the last processed document."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + _PREPARATION_SECONDS
    snapshots = await _read_snapshots(
        db, source_site_codes or _DEFAULT_SITES, cursor, limit + 1
    )
    result = TrackerSummaryBackfillResult(checked=0, updated=0, unchanged=0, skipped=0)
    for chunk in batched(snapshots[:limit], _CHUNK_SIZE):
        if loop.time() >= deadline:
            result.deadline_reached = True
            break
        updates: list[tuple[UUID, repo.DocumentContentVersion, dict[str, Any]]] = []
        processed = 0
        prepare = asyncio.timeout_at(deadline)
        try:
            async with prepare:
                for snapshot in chunk:
                    update = await _prepare_update(snapshot)
                    if update:
                        updates.append(
                            (snapshot.cursor.document_id, snapshot.version, update)
                        )
                    processed += 1
        except TimeoutError:
            if not prepare.expired():
                raise
            result.deadline_reached = True

        saved = await _write_chunk(db, updates)
        result.checked += processed
        result.updated += saved
        result.unchanged += processed - len(updates)
        result.skipped += len(updates) - saved
        if result.deadline_reached:
            break

    if len(snapshots) > result.checked:
        result.next_cursor = (
            snapshots[result.checked - 1].cursor if result.checked else cursor
        )
    return result
