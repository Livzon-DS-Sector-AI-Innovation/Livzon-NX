"""Admission and owner-scoped receipts for regulatory document jobs."""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC
from typing import Any
from uuid import UUID, uuid4

from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import jobs
from app.core.database import async_session_factory
from app.core.exceptions import AppException, NotFoundException
from app.core.redis import redis_client
from app.modules.regulatory_tracker import repository
from app.modules.regulatory_tracker.schemas.tracker_page import (
    TrackerAnalysisJobAccepted,
    TrackerAnalysisJobRead,
    TrackerAnalysisStats,
    TrackerSummaryBackfillCursor,
    TrackerSummaryBackfillJobAccepted,
    TrackerSummaryBackfillJobRead,
    TrackerSummaryBackfillResult,
)
from app.modules.regulatory_tracker.services.ai_analysis_service import (
    analyze_document_snapshot,
    analyze_new_documents,
    capture_analysis_input,
)
from app.modules.regulatory_tracker.services.summary_backfill_service import (
    SUMMARY_BACKFILL_TIMEOUT_SECONDS,
    backfill_document_summaries,
)

logger = logging.getLogger(__name__)
_SINGLE_TIMEOUT_SECONDS = 150
_BATCH_TIMEOUT_SECONDS = 1800
_STATUS_TTL_SECONDS = (
    max(_BATCH_TIMEOUT_SECONDS, SUMMARY_BACKFILL_TIMEOUT_SECONDS) + 300
)
_UNAVAILABLE = "法规后台任务暂不可用，请稍后重试"


def _analysis_scope(owner_id: UUID, document_id: UUID | None) -> str:
    return f"regulatory_tracker:analysis:{owner_id}:{document_id or 'batch'}"


def _backfill_scope(owner_id: UUID) -> str:
    return f"regulatory_tracker:summary_backfill:{owner_id}"


@asynccontextmanager
async def _job_store() -> AsyncIterator[None]:
    try:
        async with asyncio.timeout(3):
            yield
    except (RedisError, TimeoutError) as exc:
        logger.warning(
            "Regulatory document job store unavailable: %s",
            type(exc).__name__,
        )
        raise AppException(status_code=503, message=_UNAVAILABLE) from exc


async def _submit[Result](
    scope: str,
    request_key: str,
    timeout: int,
    run: Callable[[AsyncSession], Awaitable[Result]],
) -> UUID:
    active_key = f"{scope}:active:{request_key}"
    async with (
        _job_store(),
        redis_client.lock(
            f"{active_key}:lock",
            timeout=10,
            blocking_timeout=2,
        ),
    ):
        active = await redis_client.get(active_key)
        if active:
            internal_id = await redis_client.get(f"{scope}:receipt:{active}")
            current = (
                await jobs.get_live_job_status(internal_id) if internal_id else None
            )
            if current and current["state"] == "running":
                return UUID(active)

        job_id = uuid4()
        # Keep the generic storage key private to the owner-scoped receipt.
        internal_id = f"job:regulatory_tracker:document:{uuid4()}"
        receipt_key = f"{scope}:receipt:{job_id}"
        async with redis_client.pipeline() as records:
            records.set(receipt_key, internal_id, ex=_STATUS_TTL_SECONDS)
            records.set(active_key, str(job_id), ex=_STATUS_TTL_SECONDS)
            await records.execute()

        async def execute() -> Result | None:
            try:
                async with asyncio.timeout(timeout), async_session_factory() as db:
                    return await run(db)
            except Exception as exc:
                logger.error(
                    "Regulatory document job %s failed: %s",
                    job_id,
                    type(exc).__name__,
                )
                return None

        await jobs.submit_job(execute, task_id=internal_id, ttl=_STATUS_TTL_SECONDS)
        if await jobs.get_live_job_status(internal_id) is None:
            raise AppException(status_code=503, message=_UNAVAILABLE)
        return job_id


async def submit_single_analysis(
    db: AsyncSession,
    owner_id: UUID,
    document_id: UUID,
) -> TrackerAnalysisJobAccepted:
    document = await repository.get_document_by_id(db, document_id)
    if document is None:
        raise NotFoundException("法规文档")
    candidate = capture_analysis_input(document)
    await db.commit()

    async def run(worker_db: AsyncSession) -> bool:
        return await analyze_document_snapshot(worker_db, candidate)

    status, analyzed_at = candidate.analysis_state
    request_key = f"{candidate.content_version.fingerprint}:{status}:{analyzed_at}"
    job_id = await _submit(
        _analysis_scope(owner_id, document_id),
        request_key,
        _SINGLE_TIMEOUT_SECONDS,
        run,
    )
    return TrackerAnalysisJobAccepted(job_id=job_id)


async def submit_batch_analysis(
    owner_id: UUID,
    limit: int,
) -> TrackerAnalysisJobAccepted:
    async def run(db: AsyncSession) -> dict[str, int]:
        return await analyze_new_documents(db, limit=limit)

    job_id = await _submit(
        _analysis_scope(owner_id, None),
        str(limit),
        _BATCH_TIMEOUT_SECONDS,
        run,
    )
    return TrackerAnalysisJobAccepted(job_id=job_id)


async def _get_job(scope: str, job_id: UUID, resource: str) -> dict[str, Any]:
    async with _job_store():
        receipt_key = f"{scope}:receipt:{job_id}"
        internal_id = await redis_client.get(receipt_key)
        if not internal_id:
            raise NotFoundException(resource)
        state = await jobs.get_live_job_status(internal_id)
        if state is None:
            raise NotFoundException(resource)
    return state


async def get_analysis_job(
    owner_id: UUID,
    job_id: UUID,
    *,
    document_id: UUID | None = None,
) -> TrackerAnalysisJobRead:
    state = await _get_job(
        _analysis_scope(owner_id, document_id), job_id, "法规分析任务"
    )
    if state["state"] == "running":
        return TrackerAnalysisJobRead(job_id=job_id, status="running")
    if state["state"] == "interrupted":
        return TrackerAnalysisJobRead(job_id=job_id, status="interrupted")
    result = state.get("result")
    if state["state"] == "completed":
        if document_id is not None and result is True:
            return TrackerAnalysisJobRead(job_id=job_id, status="completed")
        if document_id is None and isinstance(result, dict):
            return TrackerAnalysisJobRead(
                job_id=job_id,
                status="completed",
                stats=TrackerAnalysisStats.model_validate(result),
            )
    return TrackerAnalysisJobRead(job_id=job_id, status="failed")


async def submit_summary_backfill(
    owner_id: UUID,
    limit: int,
    cursor: TrackerSummaryBackfillCursor | None,
) -> TrackerSummaryBackfillJobAccepted:
    async def run(db: AsyncSession) -> dict[str, Any]:
        result = await backfill_document_summaries(db, limit=limit, cursor=cursor)
        return result.model_dump(mode="json")

    request_key = str(limit)
    if cursor is not None:
        created = cursor.created_at.astimezone(UTC)
        request_key = f"{limit}:{cursor.publish_date}:{created}:{cursor.document_id}"
    job_id = await _submit(
        _backfill_scope(owner_id), request_key, SUMMARY_BACKFILL_TIMEOUT_SECONDS, run
    )
    return TrackerSummaryBackfillJobAccepted(job_id=job_id)


async def get_summary_backfill_job(
    owner_id: UUID,
    job_id: UUID,
) -> TrackerSummaryBackfillJobRead:
    state = await _get_job(_backfill_scope(owner_id), job_id, "法规摘要回填任务")
    if state["state"] == "running":
        return TrackerSummaryBackfillJobRead(job_id=job_id, status="running")
    if state["state"] == "interrupted":
        return TrackerSummaryBackfillJobRead(job_id=job_id, status="interrupted")
    result = state.get("result")
    if state["state"] == "completed" and isinstance(result, dict):
        return TrackerSummaryBackfillJobRead(
            job_id=job_id,
            status="completed",
            stats=TrackerSummaryBackfillResult.model_validate(result),
        )
    return TrackerSummaryBackfillJobRead(job_id=job_id, status="failed")
