"""Orchestrate regulatory ingestion and follow-up analysis."""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.regulatory_tracker import repository as repo
from app.modules.regulatory_tracker.crawler.site_registry import create_site_adapter
from app.modules.regulatory_tracker.crawler.types import (
    CDE_BACKFILL_TIMEOUT_SECONDS,
    CdeListingOptions,
)
from app.modules.regulatory_tracker.models import DataChannel, DataSource
from app.modules.regulatory_tracker.services.ai_analysis_service import (
    analyze_documents_by_ids,
)
from app.modules.regulatory_tracker.services.tracker_sync_service import (
    TrackerSyncService,
)

logger = logging.getLogger(__name__)


async def ingest_all_sites(db: AsyncSession, *, recent_days: int = 2) -> dict[str, Any]:
    """Return site outcomes after committing ingestion."""
    service = TrackerSyncService(db, recent_days=recent_days)
    try:
        sync_result = await service.run_all_sites()
        await db.commit()
    except (Exception, asyncio.CancelledError):
        await db.rollback()
        raise
    return sync_result


async def run_sync_job(
    db: AsyncSession,
    source: DataSource,
    channel: DataChannel,
    job_type: str,
    *,
    cde_options: CdeListingOptions | None = None,
) -> dict[str, Any]:
    """Run one site, optionally selecting CDE pages for historical ingestion."""
    source_code = source.code
    source_id, channel_id = source.id, channel.id
    site_code = source_code.lower()
    adapter = (
        create_site_adapter(site_code, cde_options=cde_options)
        if cde_options is not None else None
    )
    job = await repo.create_sync_job(
        db,
        {
            "source_id": source_id,
            "channel_id": channel_id,
            "job_type": job_type,
            "status": "running",
            "started_at": datetime.now(UTC),
        },
    )
    job_id = job.id
    # Make the running job visible and release the connection before crawling.
    await db.commit()

    error_message: str | None = None
    status = "success"
    interrupted: asyncio.CancelledError | None = None
    analysis_result = {"analyzed": 0, "failed": 0, "skipped": 0}
    totals = {
        "checked": 0,
        "accepted": 0,
        "inserted": 0,
        "updated": 0,
        "unchanged": 0,
        "rejected": 0,
    }

    try:
        service = TrackerSyncService(db, recent_days=2 if cde_options is None else None)
        site_result = await service.run_site(
            site_code,
            source_id=source_id,
            channel_id=channel_id,
            adapter=adapter,
            timeout_seconds=CDE_BACKFILL_TIMEOUT_SECONDS if cde_options else None,
        )
        # Release the ingestion lock before making follow-up model calls.
        await db.commit()
        totals = site_result["totals"]
        error_message = site_result.get("error")
        changed_document_ids = site_result["changed_document_ids"]
        if changed_document_ids:
            analysis_result = await analyze_documents_by_ids(
                db,
                [uuid.UUID(document_id) for document_id in changed_document_ids[:20]],
            )
        if error_message:
            status = "failed"
    except (Exception, asyncio.CancelledError) as exc:
        await db.rollback()
        status = "failed"
        if isinstance(exc, asyncio.CancelledError):
            interrupted = exc
            error_message = "法规同步任务已中断"
        else:
            logger.error(
                "同步任务异常: source=%s job=%s (%s)",
                source_code, job_id, type(exc).__name__,
            )
            error_message = "法规同步任务失败"

    await repo.update_sync_job(
        db,
        job_id,
        {
            "status": status,
            "finished_at": datetime.now(UTC),
            "checked_count": totals["checked"],
            "new_count": totals["inserted"],
            "updated_count": totals["updated"],
            "error_message": error_message,
        },
    )
    await db.commit()
    if interrupted is not None:
        raise interrupted

    return {
        "job_id": str(job_id),
        "status": status,
        "checked": totals["checked"],
        "accepted": totals["accepted"],
        "inserted": totals["inserted"],
        "updated": totals["updated"],
        "unchanged": totals["unchanged"],
        "rejected": totals["rejected"],
        "new": totals["inserted"],
        "failed": 1 if error_message else 0,
        "error": error_message,
        "analysis": analysis_result,
    }
