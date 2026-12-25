import asyncio
import inspect
import json
import os
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.core.request_timing import measure_request
from app.modules.energy import ledger_api, ledger_numbers, report_runtime
from app.modules.energy.ledger_service import EnergyLedgerService
from app.modules.energy.report_runtime import ReportRuntime


def snapshot(value="0"):
    sheet = {
        "name": "Example",
        "headers": ["day", "value"],
        "cells": [{"date": "2026-07-01", "column": 2, "value": value}],
    }
    return ((UUID(int=1), json.dumps({"sheets": [sheet]})),)


async def test_response_matches_normal_route_and_rechecks_edits_and_numbers():
    db = AsyncMock()
    db.execute.return_value = Mock(all=Mock(return_value=snapshot()))
    edits = []
    db.scalars.return_value = Mock(all=Mock(return_value=edits))
    api = FastAPI()
    api.include_router(ledger_api.router)
    api.dependency_overrides[ledger_api.ledger_service] = lambda: EnergyLedgerService(
        db
    )
    url = "/reporting/workbook?year=2026&month=7&dataset=Example"
    runtime = ReportRuntime()
    try:
        async with AsyncClient(
            transport=ASGITransport(app=api), base_url="http://test"
        ) as client:
            original = await client.get(url)
            api.state.energy_reports = runtime
            assert original.status_code == 200
            with measure_request({}) as cold:
                assert (await client.get(url)).content == original.content
            assert cold.report_mode == "compute"
            with measure_request({}) as hot:
                assert (await client.get(url)).content == original.content
            assert hot.report_mode == "hit"
            assert min(hot.edits_seconds, hot.snapshot_seconds, hot.render_seconds) > 0
            assert runtime._replies["Example"] == original.content
            db.execute.return_value = Mock(all=Mock(return_value=snapshot("3.40")))
            updated = await client.get(url)
            assert updated.content != original.content
            assert db.execute.await_count == 4
            edits.append(
                SimpleNamespace(
                    dataset="example", version=5, definition={"name": "Example"}
                )
            )
            with measure_request({}) as fallback:
                edited = await client.get(url)
            assert fallback.report_mode == "fallback"
            assert edited.json()["data"]["edit_version"] == 5
            assert db.scalars.await_count == 5
    finally:
        await runtime.close()


async def test_cancel_one_reader_without_cancelling_shared_job(monkeypatch):
    runtime = ReportRuntime()
    calls = []
    started = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()

    def compute(key):
        calls.append(key)
        loop.call_soon_threadsafe(started.set)
        assert release.wait(5)
        return b"result"

    monkeypatch.setattr(report_runtime, "render_snapshot", compute)
    args = (2026, 7, "Example", snapshot())
    try:
        first = asyncio.create_task(runtime.render(*args))
        await asyncio.wait_for(started.wait(), 3)
        second = asyncio.create_task(runtime.render(*args))
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        release.set()
        assert await second == b"result"
        assert await runtime.render(*args) == b"result"
        assert calls == [args]
        assert await runtime.render(2026, 8, "Example", snapshot()) == b"result"
        assert len(calls) == 2
    finally:
        release.set()
        await runtime.close()


async def test_worker_failure_falls_back_and_failed_results_are_not_cached(monkeypatch):
    runtime = ReportRuntime()
    args = (2026, 7, "Example", snapshot())
    try:
        with monkeypatch.context() as patch:
            patch.setattr(report_runtime, "_PROCESS_THRESHOLD", 1)
            patch.setattr(
                report_runtime, "ProcessPoolExecutor", Mock(side_effect=OSError())
            )
            assert await runtime.render(*args) is None
        assert await runtime.render(*args)
        assert await runtime.render(2026, 7, "Unknown", snapshot()) is None
        assert not runtime._pending
    finally:
        await runtime.close()


async def test_spawned_worker_idle_reclamation_and_reuse(monkeypatch):
    monkeypatch.setattr(report_runtime, "_PROCESS_THRESHOLD", 1)
    runtime = ReportRuntime()
    report_runtime._cached_snapshot.cache_clear()
    try:
        assert await runtime.render(2026, 7, "Example", snapshot())
        assert report_runtime._cached_snapshot.cache_info().currsize == 0
        assert await asyncio.wait_for(runtime._ready, 45) != os.getpid()
        monkeypatch.setattr(report_runtime, "_IDLE_SECONDS", 0.05)
        result = await runtime.render(2026, 7, "Example", snapshot("12"))
        assert result and runtime._pool is not None
        assert json.loads(result)["data"]["rows"][0]["cells"]["2"]["value"] == "12"
        async with asyncio.timeout(3):
            while runtime._pool is not None:
                await asyncio.sleep(0.02)
        assert not runtime._replies and runtime._snapshot is None
        assert report_runtime._cached_snapshot.cache_info().currsize == 0
    finally:
        await runtime.close()


async def test_large_reply_not_retained(monkeypatch):
    monkeypatch.setattr(report_runtime, "_MAX_BYTES", 1)
    runtime = ReportRuntime()
    try:
        assert await runtime.render(2026, 7, "Example", snapshot())
        assert not runtime._replies and runtime._snapshot is None
    finally:
        await runtime.close()


async def test_report_dependency_and_statement_reuse_across_reads():
    assert inspect.iscoroutinefunction(ledger_api.ledger_service)
    db = AsyncMock()
    db.execute.side_effect = [
        Mock(all=Mock(return_value=rows)) for rows in (snapshot(), snapshot("2"), ())
    ]
    assert await ledger_numbers.number_snapshot(db, 2026, 7) == snapshot()
    assert await ledger_numbers.number_snapshot(db, 2026, 7) == snapshot("2")
    assert await ledger_numbers.number_snapshot(db, 2026, 8) == ()
    first, second, other = (call.args[0] for call in db.execute.await_args_list)
    assert first is second and first is not other
    assert "2026-08" in str(other.compile().params)


async def test_hot_reply_outlives_idle_worker_until_reads_stop(monkeypatch):
    runtime = ReportRuntime()
    args = (2026, 7, "Example", snapshot())
    try:
        body = await runtime.render(*args)
        assert body
        pool = Mock()
        runtime._pool = pool
        assert await runtime.render(*args) == body
        # Trigger the computation deadline while the last read is still fresh.
        runtime._timer.cancel()
        runtime._on_idle()
        pool.shutdown.assert_called_once_with(wait=False, cancel_futures=True)
        assert runtime._pool is None
        monkeypatch.setattr(report_runtime, "_PROCESS_THRESHOLD", 1)
        assert await runtime.render(*args) == body
        assert runtime._pool is None
        runtime._timer.cancel()
        runtime._last_hit -= report_runtime._IDLE_SECONDS + 1
        runtime._on_idle()
        assert runtime._snapshot is None and not runtime._replies
        assert runtime._bytes == 0 and runtime._timer is None
    finally:
        await runtime.close()
