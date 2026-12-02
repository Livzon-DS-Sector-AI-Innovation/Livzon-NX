"""Shared admission and per-job receipts for manual regulatory synchronization."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable
from typing import Any, cast
from uuid import UUID, uuid4

from redis.exceptions import RedisError

from app.core.database import async_session_factory
from app.core.exceptions import AppException
from app.core.jobs import submit_job
from app.core.redis import redis_client
from app.modules.regulatory_tracker.crawler.types import SiteListingIssue
from app.modules.regulatory_tracker.schemas.manual_sync import (
    TrackerManualSyncAnalysisRead,
    TrackerManualSyncResultRead,
    TrackerManualSyncStateRead,
    TrackerSyncOutcome,
)
from app.modules.regulatory_tracker.schemas.tracker_page import TrackerSyncStartRead
from app.modules.regulatory_tracker.services.ai_analysis_service import (
    analyze_documents_by_ids,
)
from app.modules.regulatory_tracker.services.sync_service import ingest_all_sites

logger = logging.getLogger(__name__)

_ACTIVE_KEY = "dazah:regulatory_tracker:manual_sync"
_QUEUE_TIMEOUT_SECONDS = 30
_RUN_TIMEOUT_SECONDS = 600
_CLEANUP_GRACE_SECONDS = 30
_STATUS_TTL_SECONDS = 86400
_FAILED = "法规抓取任务失败，请稍后重试"
_INTERRUPTED = "法规抓取任务已中断，请重试"
_TIMED_OUT = "法规抓取任务执行超时"
_ANALYSIS_FAILED = "法规自动分析未完成"
_ANALYSIS_INTERRUPTED = "法规自动分析已中断"
_ANALYSIS_TIMED_OUT = "法规自动分析超时"
_UNAVAILABLE = "法规抓取任务状态暂不可用，请稍后重试"
_PUBLIC_SITE_ERRORS = frozenset(
    message
    for issue in SiteListingIssue
    for message in (issue.message, issue.partial_message)
) | {"站点抓取失败", "站点入库超时", "站点入库失败"}

# The shared reservation fences writes. A receipt survives the next claim,
# including a checkpoint from a worker whose reservation has expired.
_TRANSITION = """
local active_key, receipt_key = KEYS[1], KEYS[2]
local action = ARGV[1]
local token = ARGV[2]
local clock = redis.call('TIME')
local now = tonumber(clock[1]) + tonumber(clock[2]) / 1000000
local function save(key, value)
    local encoded = cjson.encode(value)
    redis.call('SET', key, encoded, 'EX', ARGV[3])
    return encoded
end
local function reserve(status, deadline)
    save(active_key, {
        status = status, deadline = deadline, token = token, tracked = true,
    })
end

if action == 'read' then
    local raw = redis.call('GET', receipt_key)
    if not raw then return nil end
    local receipt = cjson.decode(raw)
    if receipt.deadline and receipt.deadline <= now then
        local checkpoint = receipt.result
        return save(receipt_key, {
            status = checkpoint and 'partial' or 'failed',
            started_at = receipt.started_at, completed_at = receipt.deadline,
            result = checkpoint, error = checkpoint and ARGV[5] or ARGV[4],
        })
    end
    return raw
end
local active = redis.call('GET', active_key)
local reservation = active and cjson.decode(active)
local live = reservation and reservation.deadline and reservation.deadline > now
if action == 'claim' then
    local worker_lease = tonumber(ARGV[5])
    if live then
        if not reservation.tracked then return nil end
        local remaining = reservation.deadline - now
        if reservation.status == 'queued' then remaining = remaining + worker_lease end
        return {reservation.token, math.ceil(remaining * 1000)}
    end
    local queue_lease = tonumber(ARGV[4])
    local deadline = now + queue_lease
    save(receipt_key, {status = 'queued', deadline = deadline})
    reserve('queued', deadline)
    return {token, math.ceil((queue_lease + worker_lease) * 1000)}
end
if not live or reservation.token ~= token then return 0 end
local raw = redis.call('GET', receipt_key)
if not raw then return 0 end
local receipt = cjson.decode(raw)
if not receipt.deadline or receipt.deadline <= now then return 0 end
if action == 'begin' and receipt.status == 'queued' then
    local deadline = now + tonumber(ARGV[4])
    save(receipt_key, {status = 'running', started_at = now, deadline = deadline})
    reserve('running', deadline)
    return 1
end
if action == 'checkpoint' and receipt.status == 'running' then
    receipt.result = ARGV[4]
    save(receipt_key, receipt)
    return 1
end
if action == 'finish' and receipt.status == ARGV[4] then
    save(receipt_key, {status = ARGV[5], started_at = receipt.started_at,
                       completed_at = now, result = ARGV[6], error = ARGV[7]})
    redis.call('DEL', active_key)
    return 1
end
return 0
"""


async def _transition(action: str, token: str, *args: str | int) -> Any:
    try:
        async with asyncio.timeout(3):
            return await cast(
                Awaitable[Any],
                redis_client.eval(
                    _TRANSITION, 2, _ACTIVE_KEY, f"{_ACTIVE_KEY}:receipt:{token}",
                    action, token, _STATUS_TTL_SECONDS, *args,
                ),
            )
    except (RedisError, TimeoutError) as exc:
        logger.warning(
            "Manual regulatory sync state unavailable: %s", type(exc).__name__,
        )
        raise AppException(status_code=503, message=_UNAVAILABLE) from exc


async def get_manual_sync_status(job_id: UUID) -> TrackerManualSyncStateRead:
    raw = await _transition("read", job_id.hex, _INTERRUPTED, _ANALYSIS_INTERRUPTED)
    if not raw:
        raise AppException(status_code=404, message="法规抓取任务不存在或已过期")
    state = json.loads(raw)
    status = state["status"]
    stored_result = state.get("result") if status != "running" else None
    return TrackerManualSyncStateRead.model_validate({
        "job_id": job_id,
        "status": "running" if status == "queued" else status,
        "started_at": state.get("started_at"),
        "completed_at": state.get("completed_at"),
        "result": json.loads(stored_result) if stored_result else None,
        "error": state.get("error") or None,
    })


def _public_site_result(site: dict[str, Any]) -> dict[str, Any]:
    error = site.get("error")
    if error and (not isinstance(error, str) or error not in _PUBLIC_SITE_ERRORS):
        return {**site, "error": "站点同步失败"}
    return site


async def _run_manual_sync(token: str, recent_days: int) -> None:
    # Start the local clock before the Redis round trip. The shared deadline
    # additionally allows time for worker cancellation and session cleanup.
    timeout_at = asyncio.get_running_loop().time() + _RUN_TIMEOUT_SECONDS
    if not await _transition(
        "begin", token, _RUN_TIMEOUT_SECONDS + _CLEANUP_GRACE_SECONDS,
    ):
        return

    result: TrackerManualSyncResultRead | None = None
    status: TrackerSyncOutcome = "failed"
    error = ""
    cancelled: asyncio.CancelledError | None = None
    try:
        async with async_session_factory() as db:
            async with asyncio.timeout_at(timeout_at):
                raw = await ingest_all_sites(db, recent_days=recent_days)
                changed_ids = raw["changed_document_ids"]
                initial_count = None if changed_ids else 0
                result = TrackerManualSyncResultRead.model_validate({
                    **raw,
                    "sites": [_public_site_result(site) for site in raw["sites"]],
                    "analysis": {
                        "analyzed": initial_count,
                        "failed": initial_count,
                        "skipped": initial_count,
                    },
                })
                status = raw["status"]
                error = raw["error"] or ""
                if changed_ids:
                    if not await _transition(
                        "checkpoint", token, result.model_dump_json(),
                    ):
                        return
                    stats = await analyze_documents_by_ids(
                        db, [UUID(document_id) for document_id in changed_ids[:50]],
                    )
                    await db.commit()
                    result.analysis = TrackerManualSyncAnalysisRead.model_validate(
                        stats,
                    )
                    if stats["failed"]:
                        status = "partial"
    except (Exception, asyncio.CancelledError) as exc:
        if isinstance(exc, asyncio.CancelledError):
            cancelled = exc
            ingestion_error, analysis_error = _INTERRUPTED, _ANALYSIS_INTERRUPTED
        elif isinstance(exc, TimeoutError):
            logger.warning("Manual regulatory sync timed out: %s", token)
            ingestion_error, analysis_error = _TIMED_OUT, _ANALYSIS_TIMED_OUT
        else:
            logger.error(
                "Manual regulatory sync %s failed: %s", token, type(exc).__name__,
            )
            ingestion_error, analysis_error = _FAILED, _ANALYSIS_FAILED

        if result is None:
            status, error = "failed", ingestion_error
        elif result.analysis.analyzed is None:
            status, error = "partial", analysis_error

    try:
        await _transition(
            "finish", token, "running", status,
            result.model_dump_json() if result is not None else "", error,
        )
    except AppException:
        if cancelled is None:
            raise
    if cancelled is not None:
        raise cancelled


async def start_manual_sync(recent_days: int) -> TrackerSyncStartRead:
    job_id = uuid4()
    token = job_id.hex
    reservation = await _transition(
        "claim", token, _QUEUE_TIMEOUT_SECONDS,
        _RUN_TIMEOUT_SECONDS + _CLEANUP_GRACE_SECONDS,
    )
    if not reservation:
        raise AppException(status_code=409, message="已有抓取任务正在执行，请稍后重试")
    reserved_token, max_wait_ms = reservation
    if reserved_token != token:
        return TrackerSyncStartRead(
            job_id=UUID(reserved_token), status="running",
            message="已有抓取任务正在执行", max_wait_ms=max_wait_ms,
        )
    try:
        await submit_job(
            _run_manual_sync, task_id=f"job:regulatory_tracker:manual_sync:{token}",
            token=token, recent_days=recent_days,
        )
    except (Exception, asyncio.CancelledError) as exc:
        try:
            await _transition("finish", token, "queued", "failed", "", _FAILED)
        except AppException:
            pass  # Preserve the admission error. The queued reservation expires.
        if isinstance(exc, (RedisError, TimeoutError)):
            logger.warning(
                "Manual regulatory sync queue unavailable: %s", type(exc).__name__,
            )
            raise AppException(status_code=503, message=_UNAVAILABLE) from exc
        raise
    return TrackerSyncStartRead(
        job_id=job_id, status="started", message="法规抓取任务已启动",
        max_wait_ms=max_wait_ms,
    )
