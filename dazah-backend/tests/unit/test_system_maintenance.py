"""Admission, receipts and task drain against an explicitly isolated Redis."""

import asyncio
import json
from collections.abc import Awaitable
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException, Request
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis

from app.core import database, jobs, maintenance, maintenance_middleware
from app.core.config import get_settings
from app.platform.scheduler.engine import SchedulerEngine
from app.platform.scheduler.registry import (
    ScheduleConfig,
    SchedulerRegistry,
    TaskDefinition,
)
from app.platform.system import operations

pytest_plugins = ("tests.maintenance_fixtures",)


def _patch_pool_budget(
    monkeypatch: pytest.MonkeyPatch, size: int, overflow: int
) -> None:
    seen: set[int] = set()
    for settings in (database.settings, get_settings()):
        if id(settings) in seen:
            continue
        seen.add(id(settings))
        monkeypatch.setattr(settings, "DATABASE_POOL_SIZE", size)
        monkeypatch.setattr(settings, "DATABASE_MAX_OVERFLOW", overflow)


async def test_reboot_recovery_preserves_live_and_unverified_work(
    isolated_redis, monkeypatch,
):
    old, current, foreign = (str(uuid4()) for _ in range(3))
    monkeypatch.setattr(maintenance, "_boot_id", old)
    parent = await maintenance.admit_activity("scheduler")
    with pytest.raises(asyncio.CancelledError):
        async with maintenance.admitted_activity(parent):
            child = await maintenance.admit_activity("database-task")
            raise asyncio.CancelledError
    key = maintenance.ACTIVE_KEY
    metadata = json.loads(await isolated_redis.hget(key, child))
    assert metadata["boot_id"] == old and metadata["parent"] == parent
    monkeypatch.setattr(maintenance, "_boot_id", foreign)
    unknown = await maintenance.admit_activity("job")
    monkeypatch.setattr(maintenance, "_boot_id", current)
    live = await maintenance.admit_activity("scheduler")
    malformed = uuid4().hex
    await isolated_redis.hset(key, mapping={
        "legacy": '{"kind":"scheduler","started_at":1}', "broken": "{",
        malformed: json.dumps({**metadata, "kind": "unknown"}),
    })
    await maintenance.set_release_phase("draining")
    assert await maintenance.recover_boot_activities(current, [old, current], True) == 2
    assert set(await isolated_redis.hkeys(key)) == {
        unknown, live, "legacy", "broken", malformed,
    }
    assert await isolated_redis.get(maintenance.STATE_KEY) == "draining"
    assert await maintenance.recover_boot_activities(current, [old], True) == 0


async def test_reboot_recovery_unlocks_only_empty_drain(isolated_redis, monkeypatch):
    old, current = str(uuid4()), str(uuid4())
    monkeypatch.setattr(maintenance, "_boot_id", old)
    await maintenance.admit_activity("scheduler")
    await maintenance.set_release_phase("draining")
    with pytest.raises(ValueError):
        await maintenance.recover_boot_activities(current, [old], True)
    assert await maintenance.active_work() == {"scheduler": 1}
    monkeypatch.setattr(maintenance, "_boot_id", current)
    assert await maintenance.recover_boot_activities(current, [old], False) == 1
    assert await isolated_redis.get(maintenance.STATE_KEY) == "draining"
    assert await maintenance.recover_boot_activities(current, [old], True) == 0
    assert await isolated_redis.get(maintenance.STATE_KEY) == "starting"
    async with maintenance.business_activity("database-task"):
        assert await maintenance.active_work() == {"database-task": 1}
    with pytest.raises(maintenance.MaintenanceActiveError):
        await maintenance.admit_activity("request")


async def test_reboot_keeps_current_work_even_after_clock_jump(
    isolated_redis, monkeypatch,
):
    current = str(uuid4())
    monkeypatch.setattr(maintenance, "_boot_id", current)
    monkeypatch.setattr(maintenance, "time", SimpleNamespace(time=lambda: 1))
    async with maintenance.business_activity("scheduler"):
        await maintenance.set_release_phase("draining")
        assert await maintenance.recover_boot_activities(current, [], True) == 0
        assert await isolated_redis.get(maintenance.STATE_KEY) == "draining"
        assert await maintenance.active_work() == {"scheduler": 1}
    assert await maintenance.recover_boot_activities(current, [], True) == 0
    assert await isolated_redis.get(maintenance.STATE_KEY) == "starting"


async def test_release_preflight_pauses_new_work_and_keeps_existing_work_online(
    isolated_redis,
):
    async with maintenance.business_activity("scheduler"):
        assert await maintenance.pause_background_work("release", 60)
        assert not await maintenance.pause_background_work("other-release", 60)
        async with maintenance.business_activity("database-task"):
            report = await maintenance.release_preflight("release")
            assert report["pause_owned"] is True
            assert report["blocking"] == 2
            assert report["activities"]["scheduler"]["count"] == 1
            assert report["activities"]["scheduler"]["oldest_seconds"] >= 0
    with pytest.raises(maintenance.BackgroundPausedError):
        await maintenance.admit_activity("scheduler")
    async with maintenance.business_activity("request"):
        with pytest.raises(maintenance.BackgroundPausedError):
            await maintenance.admit_activity("sync")
        async with maintenance.business_activity("database-task"):
            assert (await maintenance.release_preflight("release"))["blocking"] == 0
        async with maintenance.business_activity("job"):
            assert (await maintenance.release_preflight("release"))["blocking"] == 1
    await maintenance.resume_background_work("other-release")
    assert (await maintenance.release_preflight("release"))["pause_owned"] is True
    await maintenance.resume_background_work("release")
    assert (await maintenance.release_preflight("release"))["pause_owned"] is False
    async with maintenance.business_activity("scheduler"):
        pass


async def test_release_preflight_reports_long_requests_and_unconfirmed_work(
    isolated_redis, monkeypatch,
):
    clock = SimpleNamespace(time=lambda: 1000)
    monkeypatch.setattr(maintenance, "time", clock)
    async with maintenance.business_activity("request"):
        async with maintenance.business_activity("database-task"):
            await isolated_redis.hset(maintenance.ACTIVE_KEY, "old-entry", "invalid")
            clock.time = lambda: 1120
            report = await maintenance.release_preflight()
            assert report["blocking"] == 2
            assert report["activities"]["request"] == {
                "count": 1,
                "oldest_seconds": 120,
            }
            assert report["activities"]["unknown"]["count"] == 1


async def test_drain_refuses_new_work_but_waits_for_admitted_parent_and_child(
    isolated_redis,
):
    async with maintenance.business_activity("request"):
        await maintenance.set_release_phase("draining")
        async with maintenance.business_activity("job"):
            assert await maintenance.active_work() == {"request": 1, "job": 1}
        assert await maintenance.active_work() == {"request": 1}
    assert await maintenance.active_work() == {}
    with pytest.raises(maintenance.MaintenanceActiveError):
        async with maintenance.business_activity("job"):
            pytest.fail("new job admitted")


async def test_cancelled_work_is_not_assumed_completed(isolated_redis):
    entered = asyncio.Event()

    async def work():
        async with maintenance.business_activity("job"):
            entered.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(work())
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await maintenance.active_work() == {"job": 1}


async def test_known_task_failure_finishes_drain_entry(isolated_redis):
    with pytest.raises(ValueError):
        async with maintenance.business_activity("job"):
            raise ValueError("fixture failure")
    assert await maintenance.active_work() == {}


@pytest.mark.parametrize("lost_reply", [False, True])
async def test_redis_restart_during_database_close(
    isolated_redis: Redis, monkeypatch: pytest.MonkeyPatch, lost_reply: bool
) -> None:
    from redis.exceptions import ConnectionError

    delete = isolated_redis.hdel
    attempts: list[str] = []

    async def interrupted(key: str, identifier: str) -> int:
        attempts.append(identifier)
        if len(attempts) == 1:
            if lost_reply:
                await cast(Awaitable[int], delete(key, identifier))
                raise TimeoutError
            raise ConnectionError
        return await cast(Awaitable[int], delete(key, identifier))

    async with maintenance.business_activity("job"):
        with monkeypatch.context() as patch:
            patch.setattr(isolated_redis, "hdel", interrupted)
            async with database.async_session_factory():
                await maintenance.set_release_phase("draining")
                assert await maintenance.active_work() == {"job": 1, "database-task": 1}
        assert len(attempts) == 2 and attempts[0] == attempts[1]
        assert await maintenance.active_work() == {"job": 1}
    assert await maintenance.active_work() == {}


async def test_lost_admission_reply_never_starts_work(
    isolated_redis: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    from redis.exceptions import TimeoutError as RedisTimeoutError

    register = isolated_redis.eval

    async def lose_reply(script: str, count: int, *args: str) -> int:
        assert await cast(Awaitable[int], register(script, count, *args)) == 1
        raise RedisTimeoutError

    monkeypatch.setattr(isolated_redis, "eval", lose_reply)
    with pytest.raises(RedisTimeoutError):
        async with database.async_session_factory():
            pytest.fail("unconfirmed admission must not execute")
    assert await maintenance.active_work() == {}


async def test_cleanup_timeout_preserves_unconfirmed_activity(
    isolated_redis: Redis, monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    from redis.exceptions import ConnectionError

    monkeypatch.setattr(maintenance, "_FINISH_DIR", tmp_path)
    identifier = await maintenance.admit_activity("database-task")
    monkeypatch.setattr(maintenance, "_FINISH_TIMEOUT", 0.05)
    failure = AsyncMock(side_effect=ConnectionError())
    monkeypatch.setattr(isolated_redis, "hdel", failure)
    with pytest.raises(TimeoutError):
        await maintenance.finish_activity(identifier)
    assert await maintenance.active_work() == {"database-task": 1}


async def test_database_session_is_counted_until_close(isolated_redis, monkeypatch):
    async with database.async_session_factory():
        assert await maintenance.active_work() == {"database-task": 1}
    assert await maintenance.active_work() == {}
    await maintenance.set_release_phase("draining")
    with pytest.raises(maintenance.MaintenanceActiveError):
        async with database.async_session_factory():
            pytest.fail("new background DB work admitted")


async def test_cancelled_database_work_finishes_only_after_session_close(
    isolated_redis, monkeypatch
):
    entered = asyncio.Event()
    closing = asyncio.Event()
    allow_close = asyncio.Event()
    closed = asyncio.Event()

    async def close_session(_session):
        closing.set()
        await allow_close.wait()
        closed.set()

    monkeypatch.setattr(database.AsyncSession, "close", close_session)

    async def work():
        async with maintenance.business_activity("job"):
            async with database.async_session_factory():
                entered.set()
                await asyncio.Event().wait()

    task = asyncio.create_task(work())
    await entered.wait()
    task.cancel()
    await closing.wait()
    assert await maintenance.active_work() == {"job": 1, "database-task": 1}
    assert not closed.is_set()
    allow_close.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert closed.is_set()
    # The DB resource is closed; the cancelled business result is still unknown.
    assert await maintenance.active_work() == {"job": 1}


async def test_failed_database_close_keeps_drain_evidence(
    isolated_redis, monkeypatch
):
    monkeypatch.setattr(
        database.AsyncSession,
        "close",
        AsyncMock(side_effect=RuntimeError("fixture close failed")),
    )
    with pytest.raises(RuntimeError, match="fixture close failed"):
        async with database.async_session_factory():
            pass
    assert await maintenance.active_work() == {"database-task": 1}


async def test_second_cancellation_during_database_close_keeps_drain_evidence(
    isolated_redis, monkeypatch
):
    entered = asyncio.Event()
    closing = asyncio.Event()
    allow_close = asyncio.Event()
    closed = asyncio.Event()

    async def close_session(_session):
        closing.set()
        await allow_close.wait()
        closed.set()

    monkeypatch.setattr(database.AsyncSession, "close", close_session)

    async def work():
        async with database.async_session_factory():
            entered.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(work())
    await entered.wait()
    task.cancel()
    await closing.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not closed.is_set()
    assert await maintenance.active_work() == {"database-task": 1}
    # SQLAlchemy shields close; finishing later is not a confirmed caller exit.
    allow_close.set()
    await closed.wait()
    assert await maintenance.active_work() == {"database-task": 1}


async def test_attachment_warmup_budget_cancellation_leaves_no_database_entries(
    isolated_redis, monkeypatch
):
    from app.modules.quality.service import feishu_attachment_warmup as warmup

    class Targets:
        close = AsyncMock()

        async def __aiter__(self):
            yield "fixture-record", {"file_token": "fixture-file"}, "fixture-page"

    targets = Targets()
    monkeypatch.setattr(
        database.MaintenanceSession,
        "stream",
        AsyncMock(return_value=targets),
    )
    monkeypatch.setattr(warmup, "async_session_factory", database.async_session_factory)
    monkeypatch.setattr(
        warmup.get_settings(), "QUALITY_ATTACHMENT_WARMUP_ENABLED", True
    )
    cache = SimpleNamespace(prepare_disk=AsyncMock(return_value=True))
    monkeypatch.setattr(warmup, "get_attachment_cache", lambda: cache)
    budget = asyncio.timeout(None)

    def timeout(delay):
        if delay == warmup._TOTAL_BUDGET_SECONDS:
            return budget
        return asyncio.timeout(delay)

    monkeypatch.setattr(
        warmup, "asyncio", SimpleNamespace(timeout=timeout, TaskGroup=asyncio.TaskGroup)
    )
    fetching = asyncio.Event()

    async def fetch_thumbnail(*_args, disk_only):
        assert disk_only is True
        fetching.set()
        budget.reschedule(asyncio.get_running_loop().time())
        await asyncio.Event().wait()

    monkeypatch.setattr(warmup, "get_attachment_thumbnail", fetch_thumbnail)
    async with asyncio.timeout(5), maintenance.business_activity("scheduler"):
        result = await warmup.warmup_attachment_cache()
    targets.close.assert_awaited_once()
    assert fetching.is_set()
    assert result["budget_hit"] is True
    assert result["warmed"] == 0
    assert await maintenance.active_work() == {}
    await maintenance.set_release_phase("draining")
    assert await maintenance.drain_report() == '{"active": 0}'


async def test_accepted_database_work_can_finish_nested_work_during_drain(
    isolated_redis,
):
    async with database.async_session_factory():
        await maintenance.set_release_phase("draining")
        async with database.async_session_factory():
            assert await maintenance.active_work() == {"database-task": 2}
    assert await maintenance.active_work() == {}


async def test_job_spawn_failure_leaves_no_false_active_task(
    isolated_redis, monkeypatch
):
    monkeypatch.setattr(jobs, "cache_set", AsyncMock())
    monkeypatch.setattr(jobs, "cache_delete", AsyncMock())

    def cannot_spawn(_coroutine):
        raise RuntimeError("fixture cannot spawn")

    monkeypatch.setattr(jobs.asyncio, "create_task", cannot_spawn)
    with pytest.raises(RuntimeError, match="cannot spawn"):
        await jobs.submit_job(AsyncMock())
    assert await maintenance.active_work() == {}


async def test_starting_allows_bootstrap_but_refuses_public_requests(isolated_redis):
    await maintenance.set_release_phase("starting")
    async with database.async_session_factory():
        assert (await maintenance.active_work())["database-task"] == 1
    with pytest.raises(maintenance.MaintenanceActiveError):
        async with maintenance.business_activity("request"):
            pytest.fail("public request admitted while starting")
    for kind in ("scheduler", "job", "event"):
        with pytest.raises(maintenance.MaintenanceActiveError):
            async with maintenance.business_activity(kind):
                pytest.fail("business work admitted before readiness")


def test_invalid_phase_rejected():
    with pytest.raises(ValueError):
        asyncio.run(maintenance.set_release_phase("ignored"))


async def test_corrupt_receipt_is_not_reported_as_missing_or_completed(
    isolated_redis, receipt_app
):
    identifier = str(uuid4())
    await isolated_redis.hset(
        maintenance_middleware.receipt_key("actor-a", identifier),
        "fixture",
        "invalid fixture json",
    )
    async with AsyncClient(
        transport=ASGITransport(app=receipt_app), base_url="http://fixture"
    ) as client:
        result = await client.get(f"/api/v1/system/operations/{identifier}")
    assert result.status_code == 503
    assert "请勿重复提交" in result.text


@pytest.fixture
def receipt_app():
    app = FastAPI()
    app.include_router(operations.router, prefix="/api/v1/system")
    app.add_middleware(maintenance_middleware.MaintenanceMiddleware)
    app.state.writes = 0
    app.state.actor = "actor-a"
    app.state.wait = None

    @app.middleware("http")
    async def authenticate(request, call_next):
        request.state.audit_user_id = app.state.actor
        return await call_next(request)

    async def owner():
        if app.state.actor is None:
            raise HTTPException(401, "Login required")
        return SimpleNamespace(id=app.state.actor)

    app.dependency_overrides[operations.require_current_user] = owner

    @app.get("/api/v1/quality/records")
    async def records():
        return {"items": []}

    @app.post("/api/v1/quality/critical-write")
    async def write(request: Request):
        await request.json()
        app.state.writes += 1
        if app.state.wait:
            await app.state.wait.wait()
        return {"id": "business-fixture"}

    @app.post("/api/v1/quality/partial-failure")
    async def partial_failure():
        app.state.writes += 1
        raise HTTPException(502, "external acknowledgement unavailable")

    return app


async def test_confirmed_reads_can_refresh_without_poisoning_write_guard(
    isolated_redis, receipt_app
):
    identifier = str(uuid4())
    headers = {"X-Dazah-Operation-ID": identifier}
    async with AsyncClient(
        transport=ASGITransport(app=receipt_app), base_url="http://fixture"
    ) as client:
        for _ in range(2):
            assert (
                await client.get("/api/v1/quality/records", headers=headers)
            ).status_code == 200
        result = await client.get(f"/api/v1/system/operations/{identifier}")
        assert [
            (record["method"], record["state"]) for record in result.json()["receipts"]
        ] == [("GET", "completed")]
        key = maintenance_middleware.receipt_key("actor-a", identifier)
        assert 0 < await isolated_redis.ttl(key) <= 300
        assert (
            await client.post(
                "/api/v1/quality/critical-write", json={}, headers=headers
            )
        ).status_code == 200
        assert 300 < await isolated_redis.ttl(key) <= 7 * 24 * 3600
        result = await client.get(f"/api/v1/system/operations/{identifier}")
        assert {record["method"] for record in result.json()["receipts"]} == {
            "GET",
            "POST",
        }
        assert (
            await client.post(
                "/api/v1/quality/critical-write", json={}, headers=headers
            )
        ).status_code == 409
        assert receipt_app.state.writes == 1


async def test_duplicate_write_runs_once_and_owner_can_query_metadata(
    isolated_redis, receipt_app
):
    identifier = str(uuid4())
    async with AsyncClient(
        transport=ASGITransport(app=receipt_app), base_url="http://fixture"
    ) as client:
        args = {
            "json": {"input": "fixture"},
            "headers": {"X-Dazah-Operation-ID": identifier},
        }
        first = await client.post("/api/v1/quality/critical-write", **args)
        second = await client.post("/api/v1/quality/critical-write", **args)
        assert first.status_code == 200
        assert second.status_code == 409
        assert receipt_app.state.writes == 1
        result = await client.get(f"/api/v1/system/operations/{identifier}")
        assert result.status_code == 200
        assert result.json()["receipts"][0]["state"] == "completed"
        assert "input" not in result.text and "business-fixture" not in result.text
        receipt_app.state.actor = "actor-b"
        assert (
            await client.get(f"/api/v1/system/operations/{identifier}")
        ).status_code == 404
        receipt_app.state.actor = None
        assert (
            await client.get(f"/api/v1/system/operations/{identifier}")
        ).status_code == 401


async def test_inflight_write_stays_counted_and_concurrent_duplicate_is_refused(
    isolated_redis, receipt_app
):
    identifier = str(uuid4())
    receipt_app.state.wait = asyncio.Event()
    async with AsyncClient(
        transport=ASGITransport(app=receipt_app), base_url="http://fixture"
    ) as client:
        args = {"json": {}, "headers": {"X-Dazah-Operation-ID": identifier}}
        task = asyncio.create_task(
            client.post("/api/v1/quality/critical-write", **args)
        )
        for _ in range(100):
            if receipt_app.state.writes:
                break
            await asyncio.sleep(0.01)
        assert await maintenance.active_work() == {"request": 1}
        assert (
            await client.post("/api/v1/quality/critical-write", **args)
        ).status_code == 409
        await maintenance.set_release_phase("draining")
        assert (
            await client.post("/api/v1/quality/critical-write", json={})
        ).status_code == 503
        assert receipt_app.state.writes == 1
        receipt_app.state.wait.set()
        assert (await task).status_code == 200
        assert await maintenance.active_work() == {}


async def test_partial_failure_retains_unknown_receipt_and_never_reexecutes(
    isolated_redis, receipt_app
):
    identifier = str(uuid4())
    async with AsyncClient(
        transport=ASGITransport(app=receipt_app), base_url="http://fixture"
    ) as client:
        headers = {"X-Dazah-Operation-ID": identifier}
        assert (
            await client.post("/api/v1/quality/partial-failure", headers=headers)
        ).status_code == 502
        assert (
            await client.post("/api/v1/quality/partial-failure", headers=headers)
        ).status_code == 409
        result = await client.get(f"/api/v1/system/operations/{identifier}")
        assert result.json()["receipts"][0]["state"] == "unknown"
        assert receipt_app.state.writes == 1
        assert (
            await isolated_redis.ttl(
                maintenance_middleware.receipt_key("actor-a", identifier)
            )
            == -1
        )


async def test_redis_failure_refuses_execution_and_lookup_returns_503(
    monkeypatch, receipt_app
):
    from redis.exceptions import ConnectionError

    unavailable = SimpleNamespace(
        eval=AsyncMock(side_effect=ConnectionError()),
        hdel=AsyncMock(return_value=0),
        hvals=AsyncMock(side_effect=ConnectionError()),
    )
    monkeypatch.setattr(maintenance, "redis_client", unavailable)
    monkeypatch.setattr(operations, "redis_client", unavailable)
    async with AsyncClient(
        transport=ASGITransport(app=receipt_app), base_url="http://fixture"
    ) as client:
        assert (
            await client.post("/api/v1/quality/critical-write", json={})
        ).status_code == 503
        assert receipt_app.state.writes == 0
        assert (
            await client.get(f"/api/v1/system/operations/{uuid4()}")
        ).status_code == 503


async def test_jobs_remain_in_drain_until_their_result_is_recorded(
    isolated_redis, monkeypatch
):
    monkeypatch.setattr(jobs, "cache_set", AsyncMock())
    monkeypatch.setattr(jobs, "cache_delete", AsyncMock())
    gate = asyncio.Event()
    await jobs.submit_job(lambda: gate.wait())
    await maintenance.set_release_phase("draining")
    assert await maintenance.active_work() == {"job": 1}
    with pytest.raises(maintenance.MaintenanceActiveError):
        await jobs.submit_job(lambda: gate.wait())
    gate.set()
    for _ in range(100):
        if not await maintenance.active_work():
            break
        await asyncio.sleep(0.01)
    assert await maintenance.active_work() == {}


@pytest.mark.parametrize("online", [False, True])
async def test_scheduler_refuses_new_tasks_without_losing_due_time(
    isolated_redis, online,
):
    if online:
        assert await maintenance.pause_background_work("release", 60)
    else:
        await maintenance.set_release_phase("draining")
    engine = SchedulerEngine(SchedulerRegistry())
    work = AsyncMock()
    task = TaskDefinition("fixture-task", ScheduleConfig(), work)
    await engine._maybe_run_task(task, SimpleNamespace())
    work.assert_not_awaited()
    assert task.name not in engine._last_run
    if online:
        await maintenance.resume_background_work("release")
    else:
        await maintenance.set_release_phase("normal")
    await engine._maybe_run_task(task, SimpleNamespace())
    work.assert_awaited_once()
    assert await maintenance.active_work() == {}


async def test_drain_replays_only_confirmed_closes(
    isolated_redis: Redis, monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    from redis.exceptions import ConnectionError

    monkeypatch.setattr(maintenance, "_FINISH_DIR", tmp_path)
    live = await maintenance.admit_activity("database-task")
    with monkeypatch.context() as patch:
        patch.setattr(maintenance, "_FINISH_TIMEOUT", 0.05)
        patch.setattr(isolated_redis, "hdel", AsyncMock(side_effect=ConnectionError()))
        with pytest.raises(TimeoutError):
            async with database.async_session_factory():
                pass
    assert await maintenance.active_work() == {"database-task": 2}
    # An interrupted replay must retain the proof for a later polling worker.
    with monkeypatch.context() as patch:
        patch.setattr(isolated_redis, "hdel", AsyncMock(side_effect=ConnectionError()))
        with pytest.raises(ConnectionError):
            await maintenance.admit_activity("job")
    assert len(list(tmp_path.iterdir())) == 1
    await maintenance.set_release_phase("draining")
    assert await maintenance.drain_report() == '{"active": 1}'
    assert await isolated_redis.hexists(maintenance.ACTIVE_KEY, live)
    assert not list(tmp_path.iterdir())
    await maintenance.finish_activity(live)
    assert await maintenance.drain_report() == '{"active": 0}'


async def test_api_limits_pressure_before_checkout(
    isolated_redis: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_pool_budget(monkeypatch, 2, 1)
    api = FastAPI()
    api.add_middleware(maintenance_middleware.MaintenanceMiddleware, journal=False)
    entered = asyncio.Event()
    release = asyncio.Event()
    count = 0
    peak = 0

    @api.get("/api/v1/probe")
    async def probe() -> dict[str, bool]:
        nonlocal count, peak
        count += 1
        peak = max(count, peak)
        entered.set()
        await release.wait()
        count -= 1
        return {"ok": True}

    async with AsyncClient(
        transport=ASGITransport(app=api), base_url="http://test"
    ) as client:
        first = asyncio.create_task(client.get("/api/v1/probe"))
        await asyncio.wait_for(entered.wait(), 2)
        waiting = asyncio.create_task(client.get("/api/v1/probe"))
        await asyncio.sleep(0.1)
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        release.set()
        assert (await first).json() == {"ok": True}
        assert (await client.get("/api/v1/probe")).status_code == 200
        assert peak == 1
        assert await maintenance.active_work() == {}


async def test_worker_replays_after_lost_ack(
    isolated_redis: Redis, monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    from redis.exceptions import ConnectionError

    monkeypatch.setattr(maintenance, "_FINISH_DIR", tmp_path)
    finished = await maintenance.admit_activity("job")
    with monkeypatch.context() as patch:
        patch.setattr(maintenance, "_FINISH_TIMEOUT", 0.05)
        patch.setattr(isolated_redis, "hdel", AsyncMock(side_effect=ConnectionError()))
        with pytest.raises(TimeoutError):
            await maintenance.finish_activity(finished)
    # Redis applied the original delete but the response never arrived.
    await isolated_redis.hdel(maintenance.ACTIVE_KEY, finished)
    async with maintenance.business_activity("scheduler"):
        assert await maintenance.active_work() == {"scheduler": 1}
    assert not list(tmp_path.iterdir())


async def test_queue_timeout_refuses_before_execution(
    isolated_redis: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    api = FastAPI()
    barrier = maintenance_middleware.MaintenanceMiddleware(api, journal=False)
    assert barrier._slots is not None
    acquire = AsyncMock(side_effect=TimeoutError())
    monkeypatch.setattr(barrier._slots, "acquire", acquire)
    async with AsyncClient(
        transport=ASGITransport(app=barrier), base_url="http://test"
    ) as client:
        response = await client.post("/api/v1/probe")
        assert response.status_code == 503
        assert response.headers["Retry-After"] == "5"
        assert response.json() == {"message": "请求繁忙，尚未受理本次操作"}
        assert await maintenance.active_work() == {}


async def test_report_queue_leaves_interactive_requests_and_writes_runnable(
    isolated_redis: Redis, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.main import app

    outer = next(
        entry for entry in app.user_middleware
        if entry.cls is maintenance_middleware.MaintenanceMiddleware
        and entry.kwargs.get("journal") is False
    )
    path = "/api/v1/energy/reporting/workbook"
    assert path in outer.kwargs["bulk_reads"]
    _patch_pool_budget(monkeypatch, 5, 5)
    api = FastAPI()
    api.add_middleware(outer.cls, **outer.kwargs)
    release = asyncio.Event()
    full = asyncio.Event()
    entered = 0

    @api.get(path)
    async def report():
        nonlocal entered
        entered += 1
        if entered == 2:
            full.set()
        await release.wait()
        return {"ok": True}

    @api.post(path)
    @api.post("/api/v1/approval")
    @api.get("/api/v1/query")
    async def interactive():
        return {"ok": True}

    async with AsyncClient(
        transport=ASGITransport(app=api), base_url="http://test"
    ) as client:
        tasks = [asyncio.create_task(client.get(path)) for _ in range(12)]
        try:
            await asyncio.wait_for(full.wait(), 3)
            responses = await asyncio.wait_for(
                asyncio.gather(
                    client.get("/api/v1/query"),
                    client.post("/api/v1/approval"),
                    client.post(path),
                ),
                3,
            )
            assert all(r.status_code == 200 for r in responses)
            assert entered == 2
            tasks[-1].cancel()
            with pytest.raises(asyncio.CancelledError):
                await tasks[-1]
        finally:
            release.set()
            results = await asyncio.gather(*tasks, return_exceptions=True)
        assert all(r.status_code == 200 for r in results[:-1])
        assert entered == 11
        assert await maintenance.active_work() == {}


async def test_report_releases_its_slot_on_shared_queue_timeout(
    isolated_redis: Redis, monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = FastAPI()
    path = "/api/v1/report"
    barrier = maintenance_middleware.MaintenanceMiddleware(
        api, journal=False, bulk_reads=frozenset({path})
    )
    assert barrier._slots is not None
    monkeypatch.setattr(
        barrier._slots, "acquire", AsyncMock(side_effect=TimeoutError())
    )
    async with AsyncClient(
        transport=ASGITransport(app=barrier), base_url="http://test"
    ) as client:
        for _ in range(3):
            response = await asyncio.wait_for(client.get(path), 2)
            assert response.status_code == 503
            assert response.headers["Retry-After"] == "5"
            assert not barrier._bulk_slots.locked()
    assert await maintenance.active_work() == {}
