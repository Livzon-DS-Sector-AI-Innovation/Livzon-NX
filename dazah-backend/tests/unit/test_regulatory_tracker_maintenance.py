import asyncio
import json
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy.exc import SQLAlchemyError

from app.core import jobs, maintenance
from app.core.maintenance_middleware import MaintenanceMiddleware
from app.modules.regulatory_tracker import scheduled
from app.modules.regulatory_tracker.api import routes
from app.modules.regulatory_tracker.crawler.types import (
    BaseRegulationCrawlerAdapter,
    SiteListing,
    SiteListingIssue,
)
from app.modules.regulatory_tracker.services import (
    content_summary_service,
    model_request_coordination,
    site_listing_coordination,
    sync_service,
)
from app.modules.regulatory_tracker.services import manual_sync_service as sync
from app.platform.scheduler import engine as scheduler_engine
from app.platform.scheduler.registry import SchedulerRegistry

pytest_plugins = ("tests.maintenance_fixtures",)

_START = "/api/v1/regulatory-documents/sync"
_STATUS = f"{_START}/status"


def _status(job_id):
    return f"{_STATUS}?jobId={job_id}"


def _receipt(job_id):
    return f"{sync._ACTIVE_KEY}:receipt:{UUID(str(job_id)).hex}"


async def _expire_receipt(redis, job_id):
    for key in (sync._ACTIVE_KEY, _receipt(job_id)):
        stored = json.loads(await redis.get(key))
        stored["deadline"] = 1
        await redis.set(key, json.dumps(stored), keepttl=True)


def _sync_result(status="completed", sites=None, error=None):
    totals = dict.fromkeys(
        ("checked", "accepted", "inserted", "updated", "unchanged", "rejected"), 0,
    )
    return {
        "status": status,
        "error": error,
        "totals": totals,
        "sites": [
            {
                "totals": totals, "rejection_reasons": {},
                "changed_document_ids": [], **site,
            }
            for site in sites or [{
                "site_code": "ema", "site_name": "欧洲药品管理局",
                "status": "completed", "error": None,
            }]
        ],
        "changed_document_ids": [],
        "bootstrap": {
            "created_sources": 0, "created_channels": 0,
            "site_count": 1, "sites": ["ema"],
        },
        "analysis": {"analyzed": 0, "failed": 0, "skipped": 0},
    }


@pytest.fixture
async def sync_client(isolated_redis, monkeypatch):
    monkeypatch.setattr(sync, "redis_client", isolated_redis)
    app = FastAPI()
    app.include_router(routes.router, prefix="/api/v1")
    app.add_middleware(MaintenanceMiddleware)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://fixture"
    ) as client:
        yield client


async def test_polling_keeps_previous_receipt_during_a_new_run(
    sync_client, monkeypatch,
):
    initial = _sync_result()
    initial["totals"]["inserted"] = 1
    next_run = _sync_result("failed", error="没有已接入的法规站点")
    crawl = AsyncMock(side_effect=[initial, next_run])
    queue = AsyncMock()
    monkeypatch.setattr(sync, "ingest_all_sites", crawl)
    monkeypatch.setattr(sync, "submit_job", queue)

    first = (await sync_client.post(_START)).json()["data"]
    first_call = queue.await_args
    await first_call.args[0](
        first_call.kwargs["token"], first_call.kwargs["recent_days"],
    )
    second = (await sync_client.post(_START)).json()["data"]
    assert first["job_id"] != second["job_id"]
    first_status = _status(first["job_id"])
    second_status = _status(second["job_id"])
    result = (await sync_client.get(first_status)).json()["data"]
    assert result["status"] == "completed"
    assert result["result"]["totals"]["inserted"] == 1
    assert (await sync_client.get(second_status)).json()["data"]["status"] == "running"

    second_call = queue.await_args
    await second_call.args[0](
        second_call.kwargs["token"], second_call.kwargs["recent_days"],
    )
    assert (await sync_client.get(second_status)).json()["data"]["status"] == "failed"
    assert (await sync_client.get(first_status)).json()["data"] == result


async def test_missing_receipt_never_falls_back_to_the_active_job(
    sync_client, isolated_redis, monkeypatch,
):
    monkeypatch.setattr(sync, "submit_job", AsyncMock())
    first = (await sync_client.post(_START)).json()["data"]
    assert (await sync_client.get(_STATUS)).status_code == 422
    assert (await sync_client.get(_status("invalid"))).status_code == 422
    assert (await sync_client.get(_status(uuid4()))).status_code == 404
    await _expire_receipt(isolated_redis, first["job_id"])
    next_job = (await sync_client.post(_START)).json()["data"]
    await isolated_redis.delete(_receipt(first["job_id"]))
    missing = await sync_client.get(_status(first["job_id"]))
    assert missing.status_code == 404
    assert missing.json()["detail"] == "法规抓取任务不存在或已过期"
    active = (await sync_client.get(_status(next_job["job_id"]))).json()["data"]
    assert active["status"] == "running"


async def test_poll_wait_budget_follows_the_active_lease(
    sync_client, isolated_redis, monkeypatch,
):
    queue = AsyncMock()
    monkeypatch.setattr(sync, "submit_job", queue)
    reply = await sync_client.post(_START)
    assert reply.status_code == 200
    first = reply.json()["data"]
    worker_lease = sync._RUN_TIMEOUT_SECONDS + sync._CLEANUP_GRACE_SECONDS
    queue_and_worker_ms = 1000 * (sync._QUEUE_TIMEOUT_SECONDS + worker_lease)
    assert first["max_wait_ms"] == queue_and_worker_ms

    queued = (await sync_client.post(_START)).json()["data"]
    assert queued["job_id"] == first["job_id"]
    assert worker_lease * 1000 < queued["max_wait_ms"] <= queue_and_worker_ms

    token = queue.await_args.kwargs["token"]
    assert await sync._transition("begin", token, worker_lease)
    running = (await sync_client.post(_START)).json()["data"]
    assert running["job_id"] == first["job_id"]
    assert running["max_wait_ms"] > sync._RUN_TIMEOUT_SECONDS * 1000
    assert running["max_wait_ms"] <= worker_lease * 1000

    seconds, micros = await isolated_redis.time()
    for key in (sync._ACTIVE_KEY, _receipt(first["job_id"])):
        record = json.loads(await isolated_redis.get(key))
        record["deadline"] = seconds + micros / 1_000_000 + 5
        await isolated_redis.set(key, json.dumps(record), keepttl=True)
    closing = (await sync_client.post(_START)).json()["data"]
    assert closing["job_id"] == first["job_id"]
    assert 0 < closing["max_wait_ms"] <= 5000
    queue.assert_awaited_once()


async def test_existing_legacy_admission_prevents_duplicate_worker(
    sync_client, isolated_redis, monkeypatch,
):
    queue = AsyncMock()
    monkeypatch.setattr(sync, "submit_job", queue)
    seconds, _ = await isolated_redis.time()
    await isolated_redis.set(sync._ACTIVE_KEY, json.dumps({
        "status": "running", "token": uuid4().hex, "deadline": seconds + 30,
    }))

    assert (await sync_client.post(_START)).status_code == 409
    queue.assert_not_awaited()
    await isolated_redis.delete(sync._ACTIVE_KEY)
    assert (await sync_client.post(_START)).json()["data"]["status"] == "started"


async def test_crawler_is_drained_and_new_manual_sync_is_rejected(
    sync_client, isolated_redis, monkeypatch,
):
    entered = asyncio.Event()
    gate = asyncio.Event()

    class Adapter(BaseRegulationCrawlerAdapter):
        async def fetch_recent_documents(self):
            entered.set()
            await gate.wait()
            return SiteListing([])

    async def crawl(_db, *, recent_days):
        assert recent_days == 2
        observation = await site_listing_coordination.fetch_site_observation(
            "ema", Adapter(), timeout_seconds=3,
        )
        assert observation.records == []
        return _sync_result()

    monkeypatch.setattr(site_listing_coordination, "redis_client", isolated_redis)
    monkeypatch.setattr(sync, "ingest_all_sites", crawl)
    response = await sync_client.post(_START)
    assert response.status_code == 200
    assert response.json()["data"]["status"] == "started"
    job_id = response.json()["data"]["job_id"]
    async with asyncio.timeout(3):
        await entered.wait()
        assert (await sync_client.get(_status(job_id))).json()["data"]["started_at"] > 0
        await maintenance.set_release_phase("draining")
        assert await maintenance.active_work() == {"job": 1, "database-task": 1}
        assert (await sync_client.post(_START)).status_code == 503
        gate.set()
        await asyncio.gather(*jobs._running_tasks)
    assert await maintenance.active_work() == {}


async def test_shared_summary_keeps_manual_and_scheduled_work_draining(
    sync_client, isolated_redis, monkeypatch,
):
    provider_entered = asyncio.Event()
    scheduled_waiting = asyncio.Event()
    release_provider = asyncio.Event()

    async def model(*args, **kwargs):
        provider_entered.set()
        await release_provider.wait()
        return {"summary": "同一份法规摘要"}

    provider = AsyncMock(side_effect=model)
    monkeypatch.setattr(content_summary_service.llm_client, "chat_json", provider)
    monkeypatch.setattr(model_request_coordination, "redis_client", isolated_redis)
    monkeypatch.setattr(model_request_coordination, "_POLL_SECONDS", 0.01)
    transition = model_request_coordination.lease_transition

    async def observe(*args):
        state = await transition(*args)
        if isinstance(state, str) and state.startswith("running:"):
            scheduled_waiting.set()
        return state

    monkeypatch.setattr(model_request_coordination, "lease_transition", observe)

    async def crawl(_db, **kwargs):
        text = await content_summary_service.generate_short_summary(
            title="Shared summary", raw_data={"detail_content": "A synthetic notice."},
        )
        assert text == "同一份法规摘要"
        return _sync_result()

    monkeypatch.setattr(sync, "ingest_all_sites", crawl)
    monkeypatch.setattr(scheduled, "ingest_all_sites", crawl)
    monkeypatch.setattr(scheduler_engine, "is_due", lambda *_args: True)
    engine = scheduler_engine.SchedulerEngine(SchedulerRegistry())
    try:
        async with asyncio.timeout(5):
            started = await sync_client.post(_START)
            assert started.json()["data"]["status"] == "started"
            await provider_entered.wait()
            manual_tasks = tuple(jobs._running_tasks)

            async with asyncio.TaskGroup() as group:
                group.create_task(engine._maybe_run_generator(
                    scheduled.RegulatoryTrackerNightlySyncGenerator(),
                    scheduler_engine.get_settings(),
                ))
                await scheduled_waiting.wait()
                await maintenance.set_release_phase("draining")
                assert await maintenance.active_work() == {
                    "job": 1, "scheduler": 1, "database-task": 2,
                }
                assert (await sync_client.post(_START)).status_code == 503
                release_provider.set()
                await asyncio.gather(*manual_tasks)
    finally:
        release_provider.set()
    provider.assert_awaited_once()
    assert await maintenance.active_work() == {}


async def test_concurrent_http_requests_share_reservation_before_worker_starts(
    sync_client, isolated_redis, monkeypatch,
):
    raw = _sync_result("partial", [
        {
            "site_code": "moa", "site_name": "农业农村部",
            "status": "failed", "error": "upstream diagnostic",
        },
        {
            "site_code": "ema", "site_name": "欧洲药品管理局",
            "status": "partial", "error": SiteListingIssue.RATE_LIMIT.partial_message,
        },
    ])
    crawl = AsyncMock(return_value=raw)
    queue = AsyncMock()
    monkeypatch.setattr(sync, "ingest_all_sites", crawl)
    monkeypatch.setattr(sync, "submit_job", queue)
    responses = await asyncio.gather(
        *(sync_client.post(f"{_START}?recentDays=7") for _ in range(8))
    )
    assert {response.status_code for response in responses} == {200}
    statuses = [response.json()["data"]["status"] for response in responses]
    assert statuses.count("started") == 1
    assert statuses.count("running") == 7
    job_ids = {response.json()["data"]["job_id"] for response in responses}
    job_id, = job_ids
    queue.assert_awaited_once()
    assert (await sync_client.get(_status(job_id))).json()["data"] == {
        "job_id": job_id,
        "status": "running", "started_at": None, "completed_at": None,
        "result": None, "error": None,
    }
    worker = queue.await_args.args[0]
    token = queue.await_args.kwargs["token"]
    await worker(token, queue.await_args.kwargs["recent_days"])
    assert crawl.await_count == 1
    assert crawl.await_args.kwargs == {"recent_days": 7}
    state = (await sync_client.get(_status(job_id))).json()["data"]
    assert state["status"] == "partial"
    assert state["completed_at"] >= state["started_at"] > 0
    assert state["error"] is None
    expected = {
        key: value for key, value in raw.items() if key not in {"status", "error"}
    }
    expected["sites"] = [{**raw["sites"][0], "error": "站点同步失败"}, raw["sites"][1]]
    assert state["result"] == expected
    assert raw["sites"][0]["error"] == "upstream diagnostic"
    assert "upstream diagnostic" not in await isolated_redis.get(_receipt(job_id))
    assert await isolated_redis.ttl(_receipt(job_id)) > 0


async def test_all_sites_failed_keeps_diagnostics(sync_client, monkeypatch):
    raw = _sync_result("failed", [{
        "site_code": "ema", "site_name": "欧洲药品管理局",
        "status": "failed", "error": SiteListingIssue.RATE_LIMIT.message,
    }], error="所有已接入的法规站点均未能完成同步")
    monkeypatch.setattr(sync, "ingest_all_sites", AsyncMock(return_value=raw))
    queue = AsyncMock()
    monkeypatch.setattr(sync, "submit_job", queue)

    started = (await sync_client.post(_START)).json()["data"]
    assert started["status"] == "started"
    await queue.await_args.args[0](
        token=queue.await_args.kwargs["token"],
        recent_days=queue.await_args.kwargs["recent_days"],
    )
    state = (await sync_client.get(_status(started["job_id"]))).json()["data"]
    assert state["status"] == "failed"
    assert state["error"] == raw["error"]
    assert state["result"]["sites"] == raw["sites"]
    assert state["result"]["totals"] == raw["totals"]
    assert (await sync_client.post(_START)).json()["data"]["status"] == "started"


@pytest.mark.parametrize(
    "interrupted", [False, True], ids=["counted-failure", "exception"],
)
async def test_analysis_failure_keeps_committed_ingestion(
    sync_client, monkeypatch, interrupted,
):
    document_id = uuid4()
    raw = _sync_result()
    raw["totals"]["inserted"] = 1
    raw["changed_document_ids"] = [str(document_id)]
    monkeypatch.setattr(
        sync_service.TrackerSyncService, "run_all_sites", AsyncMock(return_value=raw),
    )
    counts = {"analyzed": 0, "failed": 1, "skipped": 0}
    analyze = AsyncMock(return_value=counts)
    if interrupted:
        analyze.side_effect = SQLAlchemyError("internal analysis detail")
    monkeypatch.setattr(sync, "analyze_documents_by_ids", analyze)

    started = (await sync_client.post(_START)).json()["data"]
    assert started["status"] == "started"
    async with asyncio.timeout(3):
        await asyncio.gather(*jobs._running_tasks)
    response = await sync_client.get(_status(started["job_id"]))
    assert response.status_code == 200
    assert response.json()["code"] == 200
    state = response.json()["data"]
    assert state["status"] == "partial"
    assert state["error"] == ("法规自动分析未完成" if interrupted else None)
    assert state["result"]["totals"]["inserted"] == 1
    assert state["result"]["changed_document_ids"] == [str(document_id)]
    expected = dict.fromkeys(counts) if interrupted else counts
    assert state["result"]["analysis"] == expected
    assert "internal analysis detail" not in response.text
    assert analyze.await_args.args[1] == [document_id]


@pytest.mark.parametrize("ending", ["timeout", "cancelled", "expired"])
async def test_analysis_checkpoint_survives_interruption(
    ending, sync_client, isolated_redis, monkeypatch,
):
    raw = _sync_result()
    raw["totals"]["inserted"] = 1
    raw["changed_document_ids"] = [str(uuid4())]
    monkeypatch.setattr(sync, "ingest_all_sites", AsyncMock(return_value=raw))
    entered = asyncio.Event()
    release = asyncio.Event()

    async def analyze(db, ids):
        assert not db.in_transaction()
        entered.set()
        await release.wait()
        return {"analyzed": 1, "failed": 0, "skipped": 0}

    monkeypatch.setattr(sync, "analyze_documents_by_ids", analyze)
    if ending == "timeout":
        monkeypatch.setattr(sync, "_RUN_TIMEOUT_SECONDS", 0.5)

    started = (await sync_client.post(_START)).json()["data"]
    assert started["status"] == "started"
    job_id = started["job_id"]
    async with asyncio.timeout(3):
        await entered.wait()
        task, = jobs._running_tasks
        state = (await sync_client.get(_status(job_id))).json()["data"]
        assert state["status"] == "running" and state["result"] is None
        if ending == "cancelled":
            task.cancel()
        if ending == "expired":
            await _expire_receipt(isolated_redis, job_id)
            monkeypatch.setattr(sync, "submit_job", AsyncMock())
            replacement = (await sync_client.post(_START)).json()["data"]
            assert replacement["status"] == "started"
            assert replacement["job_id"] != job_id
            release.set()
        await asyncio.gather(task, return_exceptions=True)

    response = await sync_client.get(_status(job_id))
    assert response.status_code == 200
    state = response.json()["data"]
    assert state["status"] == "partial"
    assert state["error"] == (
        "法规自动分析超时" if ending == "timeout" else "法规自动分析已中断"
    )
    assert state["result"]["totals"]["inserted"] == 1
    assert state["result"]["sites"] == raw["sites"]
    assert state["result"]["analysis"] == {
        "analyzed": None, "failed": None, "skipped": None,
    }


async def test_legacy_status_without_site_outcomes_remains_readable(
    sync_client, isolated_redis,
):
    result = _sync_result()
    result.pop("status")
    result.pop("error")
    result["sites"][0].pop("status")
    job_id = uuid4()
    await isolated_redis.set(_receipt(job_id), json.dumps({
        "status": "completed", "started_at": 1, "completed_at": 2,
        "result": json.dumps(result), "error": "",
    }))
    response = await sync_client.get(_status(job_id))
    assert response.status_code == 200
    state = response.json()["data"]
    assert state["status"] == "completed"
    assert state["result"]["sites"][0]["status"] is None


@pytest.mark.parametrize("old_phase", ["queued", "running"])
async def test_expired_reservation_recovers_and_fences_old_worker(
    old_phase, sync_client, isolated_redis, monkeypatch,
):
    queue = AsyncMock()
    crawl = AsyncMock()
    monkeypatch.setattr(sync, "submit_job", queue)
    monkeypatch.setattr(sync, "ingest_all_sites", crawl)
    first = (await sync_client.post(_START)).json()["data"]
    worker = queue.await_args.args[0]
    old_token = queue.await_args.kwargs["token"]
    if old_phase == "running":
        assert await sync._transition("begin", old_token, 630)
    await _expire_receipt(isolated_redis, first["job_id"])

    replacement = (await sync_client.post(_START)).json()["data"]
    assert replacement["status"] == "started"
    assert replacement["job_id"] != first["job_id"]
    expired = (await sync_client.get(_status(first["job_id"]))).json()["data"]
    assert expired["status"] == "failed"
    assert expired["error"] == "法规抓取任务已中断，请重试"
    await worker(old_token, 2)
    crawl.assert_not_awaited()
    assert not await sync._transition(
        "finish", old_token, old_phase, "completed", "{}", "",
    )
    current = (await sync_client.get(_status(replacement["job_id"]))).json()["data"]
    assert current["status"] == "running"


@pytest.mark.parametrize("rejection", [
    maintenance.MaintenanceActiveError("fixture"),
    RedisConnectionError("internal address"),
])
async def test_submission_rejection_releases_reservation(
    rejection, sync_client, monkeypatch,
):
    queue = AsyncMock(side_effect=rejection)
    monkeypatch.setattr(sync, "submit_job", queue)
    assert (await sync_client.post(_START)).status_code == 503
    rejected_id = UUID(queue.await_args.kwargs["token"])
    receipt = (await sync_client.get(_status(rejected_id))).json()["data"]
    assert receipt["status"] == "failed"
    queue.side_effect = None
    assert (await sync_client.post(_START)).json()["data"]["status"] == "started"


@pytest.mark.parametrize("outcome", ["timeout", "cancelled", "failure"])
async def test_crawl_reports_terminal_state_and_can_retry(
    outcome, sync_client, monkeypatch,
):
    entered = asyncio.Event()
    stopped = asyncio.Event()

    async def crawl(*_args, **_kwargs):
        entered.set()
        try:
            if outcome == "failure":
                raise RuntimeError("upstream diagnostic")
            await asyncio.Event().wait()
        finally:
            stopped.set()

    monkeypatch.setattr(sync, "ingest_all_sites", crawl)
    if outcome == "timeout":
        monkeypatch.setattr(sync, "_RUN_TIMEOUT_SECONDS", 0.1)
    started = (await sync_client.post(_START)).json()["data"]
    assert started["status"] == "started"
    async with asyncio.timeout(3):
        await entered.wait()
        task, = jobs._running_tasks
        if outcome == "cancelled":
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert stopped.is_set()
    remaining_work = {"job": 1} if outcome == "cancelled" else {}
    assert await maintenance.active_work() == remaining_work
    state = (await sync_client.get(_status(started["job_id"]))).json()["data"]
    assert state["status"] == "failed"
    assert state["result"] is None
    assert state["completed_at"] >= state["started_at"] > 0
    assert state["error"] == {
        "timeout": "法规抓取任务执行超时",
        "cancelled": "法规抓取任务已中断，请重试",
        "failure": "法规抓取任务失败，请稍后重试",
    }[outcome]
    monkeypatch.setattr(sync, "submit_job", AsyncMock())
    assert (await sync_client.post(_START)).json()["data"]["status"] == "started"


async def test_sync_state_outage_fails_closed(sync_client, monkeypatch):
    state_store = AsyncMock()
    state_store.eval.side_effect = RedisConnectionError("internal address")
    queue = AsyncMock()
    monkeypatch.setattr(sync, "redis_client", state_store)
    monkeypatch.setattr(sync, "submit_job", queue)

    start = await sync_client.post(_START)
    receipt = await sync_client.get(_status(uuid4()))
    for response in (start, receipt):
        assert response.status_code == 503
        assert response.json()["detail"] == "法规抓取任务状态暂不可用，请稍后重试"
    queue.assert_not_awaited()
