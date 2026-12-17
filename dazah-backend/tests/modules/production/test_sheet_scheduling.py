"""Production worksheet schedules share the platform lifecycle."""

import asyncio
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from app.core import maintenance
from app.modules.production import (
    dr_feishu_sync,
    fa_feishu_scheduler,
    mc_feishu_sheets_sync,
    scheduled,
)
from app.modules.production.scheduled import create_production_sheet_engines
from app.platform.scheduler import engine as engine_module

pytest_plugins = ("tests.maintenance_fixtures",)


async def test_sheet_schedules_wait_for_interval_and_resume_after_release_pause(
    isolated_redis: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    startup = datetime(2026, 1, 1, tzinfo=UTC)
    now = startup
    monkeypatch.setattr(engine_module, "datetime", SimpleNamespace(now=lambda: now))
    mc_started, mc_release, fa_started, dr_started = (
        asyncio.Event(),
        asyncio.Event(),
        asyncio.Event(),
        asyncio.Event(),
    )

    async def run_mc() -> None:
        mc_started.set()
        await mc_release.wait()

    async def run_fa() -> None:
        fa_started.set()
        raise RuntimeError("simulated FA failure")

    mc = AsyncMock(side_effect=run_mc)
    fa = AsyncMock(side_effect=run_fa)
    dr = AsyncMock(side_effect=dr_started.set)
    monkeypatch.setattr(mc_feishu_sheets_sync, "run_scheduled_mc_sync", mc)
    monkeypatch.setattr(fa_feishu_scheduler, "run_scheduled_fa_sync", fa)
    monkeypatch.setattr(dr_feishu_sync, "run_scheduled_dr_sync", dr)
    fa450 = AsyncMock()
    monkeypatch.setattr(scheduled, "run_scheduled_fa450_sync", fa450)
    mv = AsyncMock()
    monkeypatch.setattr(scheduled, "run_scheduled_mv_sync", mv)
    engines = create_production_sheet_engines()
    assert set(engines) == {
        "production.mc_feishu_sync",
        "production.fa_feishu_sync",
        "production.dr_feishu_sync",
        "production.mv_feishu_sync",
        "production.fa450_feishu_sync",
    }

    async def run_tick() -> None:
        for name, engine in engines.items():
            task = engine._registry.tasks[name]
            assert task.schedule.interval_seconds == 600
            await engine._maybe_run_task(task, object())

    now = startup + timedelta(seconds=599)
    await run_tick()
    for run in (mc, fa, dr):
        run.assert_not_awaited()

    pause = "sheet-scheduler-test"
    assert await maintenance.pause_background_work(pause, 30)
    now = startup + timedelta(minutes=10)
    await run_tick()
    for engine in engines.values():
        assert engine.get_run_history() == {}
    for run in (mc, fa, dr):
        run.assert_not_awaited()
    assert await maintenance.resume_background_work(pause)

    workers = [asyncio.create_task(engine.run()) for engine in engines.values()]
    try:
        await asyncio.wait_for(
            asyncio.gather(mc_started.wait(), fa_started.wait(), dr_started.wait()),
            timeout=3,
        )
        assert not workers[0].done()
        for engine in engines.values():
            engine.stop()
        # Shutdown waits for the unfinished MC task and prevents a new round.
        assert await maintenance.pause_background_work(pause, 30)
        preflight = await maintenance.release_preflight(pause)
        assert preflight["activities"]["scheduler"]["count"] >= 1
    finally:
        for engine in engines.values():
            engine.stop()
        mc_release.set()
        await asyncio.wait_for(asyncio.gather(*workers), timeout=3)
        await maintenance.resume_background_work(pause)

    for run in (mc, fa, dr, mv, fa450):
        run.assert_awaited_once()
    for name, engine in engines.items():
        assert engine.get_run_history() == {name: now}


async def test_sheet_schedules_restore_last_attempt_in_replacement_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    monkeypatch.setattr(engine_module, "datetime", SimpleNamespace(now=lambda: now))
    run = AsyncMock()
    monkeypatch.setattr(mc_feishu_sheets_sync, "run_scheduled_mc_sync", run)
    name = "production.mc_feishu_sync"
    replacement = create_production_sheet_engines()[name]
    task = replacement._registry.tasks[name]
    prior = now - timedelta(seconds=590)
    replacement.restore_run_history({name: prior})

    await replacement._maybe_run_task(task, object())
    run.assert_not_awaited()
    assert replacement.get_run_history() == {name: prior}
    now += timedelta(seconds=10)
    # Use the platform's normal timeout and history paths, with the Redis gate
    # exercised separately above.
    monkeypatch.setattr(engine_module, "business_activity", lambda _: nullcontext())
    await replacement._maybe_run_task(task, object())
    run.assert_awaited_once()
    assert replacement.get_run_history() == {name: now}
