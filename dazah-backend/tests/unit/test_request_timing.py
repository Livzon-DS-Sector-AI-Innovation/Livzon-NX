import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine

from app.core import maintenance_middleware, request_timing
from app.core.config import get_settings
from tests.db_safety import get_pytest_database_url


async def test_slow_request_counts_only_its_own_sql(monkeypatch, caplog) -> None:
    @asynccontextmanager
    async def admitted(kind):
        yield

    monkeypatch.setattr(maintenance_middleware, "business_activity", admitted)
    monkeypatch.setattr(request_timing, "SLOW_REQUEST_SECONDS", 0)
    engine = create_async_engine(get_pytest_database_url(get_settings()))
    request_timing.install_sql_timing(engine.sync_engine)
    try:
        api = FastAPI()
        api.add_middleware(maintenance_middleware.MaintenanceMiddleware, journal=False)
        entered = asyncio.Event()
        release = asyncio.Event()

        @api.get("/api/v1/items/{item}")
        async def read(item: str) -> int:
            if item == "private-id":
                async with engine.connect() as connection:
                    value = await connection.scalar(select(123456789))
                entered.set()
                await release.wait()
                return value
            return 0

        async with AsyncClient(
            transport=ASGITransport(app=api), base_url="http://test"
        ) as client:
            slow = asyncio.create_task(client.get("/api/v1/items/private-id?q=hidden"))
            await asyncio.wait_for(entered.wait(), timeout=3)
            try:
                assert (await client.get("/api/v1/items/other")).json() == 0
            finally:
                release.set()
            assert (await slow).json() == 123456789
    finally:
        await engine.dispose()
    logs = [r.getMessage() for r in caplog.records if r.name == request_timing.__name__]
    assert len(logs) == 2
    assert logs[0].endswith("sql_count=0")
    assert logs[1].endswith("sql_count=1")
    for line in logs:
        assert "route=/api/v1/items/{item}" in line and "queue_ms=" in line
        assert all(value not in line for value in ("private-id", "hidden", "123456789"))


def test_fast_request_and_exception_reset_timing(monkeypatch, caplog) -> None:
    ticks = iter([0.0, 0.2, 1.0, 2.5])
    monkeypatch.setattr(request_timing, "perf_counter", lambda: next(ticks))
    with request_timing.measure_request({"route": SimpleNamespace(path="/fast")}):
        pass
    with pytest.raises(TimeoutError), request_timing.measure_request({}):
        raise TimeoutError
    assert request_timing._current.get() is None
    assert "/fast" not in caplog.text
    assert "route=<unmatched> total_ms=1500.0 queue_ms=1500.0" in caplog.text


async def test_pool_checkout_and_timeout_are_separate_from_sql(caplog):
    from sqlalchemy.exc import TimeoutError as PoolTimeout

    engine = create_async_engine(
        get_pytest_database_url(get_settings()),
        poolclass=request_timing.TimedQueuePool,
        pool_size=1,
        max_overflow=0,
        pool_timeout=0.3,
    )
    try:
        async with engine.connect():
            with request_timing.measure_request(
                {"route": SimpleNamespace(path="/reports/{id}")}
            ) as timing:
                with pytest.raises(PoolTimeout):
                    async with engine.connect():
                        pytest.fail("must not exceed configured capacity")
            assert timing.pool_seconds >= 0.25
            assert timing.sql_count == 0
            assert "slow_pool_acquire route=/reports/{id}" in caplog.text
            assert "failed=True" in caplog.text
        async with engine.connect() as connection:
            assert await connection.scalar(select(1)) == 1
    finally:
        await engine.dispose()


async def test_slow_trace_links_sql_and_breaks_down_waits(monkeypatch, caplog):
    monkeypatch.setattr(request_timing, "SLOW_REQUEST_SECONDS", 0)
    monkeypatch.setattr(request_timing, "SLOW_SQL_SECONDS", 0)
    engine = create_async_engine(get_pytest_database_url(get_settings()))
    request_timing.install_sql_timing(engine.sync_engine)
    try:
        with request_timing.measure_request({}) as timing:
            timing.bulk_seconds = 0.125
            timing.admitted = timing.started + 0.25
            with request_timing.report_stage("snapshot"):
                async with engine.connect() as conn:
                    await conn.scalar(select(12345678))
            with pytest.raises(ValueError), request_timing.report_stage("render"):
                raise ValueError
            assert timing.snapshot_seconds > 0 and timing.render_seconds > 0
        assert timing.trace_id and caplog.text.count(f"trace={timing.trace_id}") == 2
        assert "bulk_queue_ms=125.0 shared_queue_ms=125.0" in caplog.text
        assert "12345678" not in caplog.text
        with request_timing.measure_request({}) as other:
            assert request_timing.current_timing() is other
        assert other.trace_id and other.trace_id != timing.trace_id
    finally:
        await engine.dispose()


async def test_burst_only_after_cache_hit_and_respects_interactive_traffic():
    gate = maintenance_middleware._BulkQueue(8)
    release = asyncio.Event()
    entered = []

    async def read(index):
        timing = request_timing.RequestTiming(request_timing.perf_counter())
        async with gate.admit(("/workbook", b"month=7"), timing):
            entered.append(index)
            timing.report_mode = "hit"
            await release.wait()

    timing = request_timing.RequestTiming(request_timing.perf_counter())
    async with (
        gate.admit(("/workbook", b"month=7"), timing),
        gate.admit(("/workbook", b"month=7"), timing),
    ):
        tasks = [asyncio.create_task(read(i)) for i in range(8)]
        await asyncio.sleep(0)
        assert not entered
        timing.bulk_seconds = 0.3
        timing.report_mode = "hit"
    try:
        await asyncio.sleep(0)
        assert entered == list(range(5))
        async with gate.admit(None, timing):
            for task in tasks[:4]:
                task.cancel()
            await asyncio.gather(*tasks[:4], return_exceptions=True)
            await asyncio.sleep(0)
            assert entered == list(range(6))
    finally:
        release.set()
        await asyncio.gather(*tasks, return_exceptions=True)
    assert entered == list(range(8))
    assert not gate.locked() and gate._active == 0 and not gate._waiting


async def test_cancel_granted_bulk_waiter_returns_capacity():
    gate = maintenance_middleware._BulkQueue(2)
    timing = request_timing.RequestTiming(request_timing.perf_counter())

    async def read():
        async with gate.admit(("/workbook", b"month=7"), timing):
            pass

    async with gate.admit(("/workbook", b"month=7"), timing):
        task = asyncio.create_task(read())
        await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not gate.locked() and not gate._waiting
    await asyncio.wait_for(read(), 1)


@pytest.mark.parametrize(("query", "waited"), [(b"month=8", 0.3), (b"month=7", 0.01)])
async def test_different_period_or_short_wait_keeps_base_limit(query, waited):
    gate = maintenance_middleware._BulkQueue(8)
    timing = request_timing.RequestTiming(request_timing.perf_counter())
    release = asyncio.Event()

    async def queued_read():
        other = request_timing.RequestTiming(request_timing.perf_counter())
        async with gate.admit(("/workbook", query), other):
            await release.wait()

    key = ("/workbook", b"month=7")
    async with gate.admit(key, timing), gate.admit(key, timing):
        tasks = [asyncio.create_task(queued_read()) for _ in range(5)]
        await asyncio.sleep(0)
        timing.bulk_seconds = waited
        timing.report_mode = "hit"
    try:
        await asyncio.sleep(0)
        assert gate._active == 2 and len(gate._waiting) == 3
    finally:
        release.set()
        await asyncio.gather(*tasks)
