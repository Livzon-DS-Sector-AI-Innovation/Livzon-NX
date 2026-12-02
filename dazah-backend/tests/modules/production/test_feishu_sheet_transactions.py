"""Test sheet transaction ownership with synthetic stages and PostgreSQL."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import database
from app.modules.production import fa_feishu_scheduler as fa
from app.modules.production import mc_feishu_sheets_sync as mc
from app.modules.production import mc_feishu_sync_api as mc_api
from app.modules.production import mc_yield_anomaly_detector as detector
from app.modules.production.feishu_sheet_transaction import sheet_sync_transaction

_CONFIG = {
    "app_id": "demo-app",
    "app_secret": "demo-secret",
    "spreadsheet_token": "demo-workbook",
}
_INSERT = text("INSERT INTO sheet_workflow_test VALUES (:stage)")


@pytest.mark.parametrize("lineage_fails", [False, True])
async def test_mc_sheet_failure_preserves_other_stages_and_lineage_commit(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, lineage_fails: bool
) -> None:
    connection = await db_session.connection()
    await connection.execute(
        text("CREATE TEMP TABLE sheet_workflow_test (stage text PRIMARY KEY)")
    )
    monkeypatch.setattr(
        mc, "_get_mc_spreadsheet_config", AsyncMock(return_value=_CONFIG)
    )
    previous_sync = "2026-01-01T00:00:00+00:00"
    monkeypatch.setattr(mc, "_last_sync", {"crude": previous_sync})

    async def bad_stage(session: AsyncSession, *source: str) -> dict[str, int]:
        await session.execute(_INSERT, {"stage": "failed-sheet"})
        await session.execute(_INSERT, {"stage": "failed-sheet"})
        return {"created_records": 1}

    async def good_stage(session: AsyncSession, *source: str) -> dict[str, int]:
        await session.execute(_INSERT, {"stage": "successful-sheet"})
        return {"created_records": 1}

    async def lineage(session: AsyncSession) -> int:
        await session.execute(_INSERT, {"stage": "lineage"})
        if lineage_fails:
            await session.execute(_INSERT, {"stage": "lineage"})
        return 1

    async def no_anomalies(session: AsyncSession) -> dict[str, int]:
        # A failed earlier stage must have released its aborted transaction.
        await session.execute(text("SELECT 1"))
        return {"detected": 0}

    monkeypatch.setitem(mc.SYNC_HANDLERS, "crude", bad_stage)
    monkeypatch.setitem(mc.SYNC_HANDLERS, "extraction", good_stage)
    monkeypatch.setattr(mc, "_sync_lineage", lineage)
    monkeypatch.setattr(detector, "run_anomaly_detection", no_anomalies)

    async with AsyncSession(
        bind=connection, join_transaction_mode="create_savepoint"
    ) as worker:
        result = await mc.run_mc_sync(["crude", "extraction"], worker)

    assert "error" in result["crude"]
    assert result["extraction"] == {"created_records": 1}
    assert result["anomaly_detection"] == {"detected": 0}
    status = json.loads((await mc_api.get_mc_sync_status()).body)["data"]["modules"]
    assert status["crude"]["last_sync"] == previous_sync
    assert status["extraction"]["last_sync"] is not None
    records = set(
        await connection.scalars(text("SELECT stage FROM sheet_workflow_test"))
    )
    if lineage_fails:
        assert "error" in result["lineage"]
        assert records == {"successful-sheet"}
    else:
        assert result["lineage"] == {"updated": 1}
        assert records == {"successful-sheet", "lineage"}


async def test_mc_scheduler_keeps_lineage_when_detection_has_no_results(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = await db_session.connection()
    await connection.execute(
        text("CREATE TEMP TABLE sheet_workflow_test (stage text PRIMARY KEY)")
    )

    async def lineage(session: AsyncSession) -> int:
        await session.execute(_INSERT, {"stage": "lineage"})
        return 1

    monkeypatch.setattr(
        database,
        "async_session_factory",
        lambda: AsyncSession(bind=connection, join_transaction_mode="create_savepoint"),
    )
    monkeypatch.setattr(mc, "MC_SYNC_MODULES", [])
    monkeypatch.setattr(
        mc, "_get_mc_spreadsheet_config", AsyncMock(return_value=_CONFIG)
    )
    monkeypatch.setattr(mc, "_sync_lineage", lineage)
    monkeypatch.setattr(
        detector, "run_anomaly_detection", AsyncMock(return_value={"detected": 0})
    )
    await mc.run_scheduled_mc_sync()
    assert (
        await connection.scalars(text("SELECT stage FROM sheet_workflow_test"))
    ).all() == ["lineage"]


async def test_fa_commits_successful_stage_after_failed_write(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = await db_session.connection()
    await connection.execute(
        text("CREATE TEMP TABLE sheet_workflow_test (stage text PRIMARY KEY)")
    )
    monkeypatch.setattr(
        fa, "_get_fa_spreadsheet_config", AsyncMock(return_value=_CONFIG)
    )

    async def bad_stage(
        session: AsyncSession, config: dict[str, str]
    ) -> dict[str, int]:
        await session.execute(_INSERT, {"stage": "failed-sheet"})
        await session.execute(_INSERT, {"stage": "failed-sheet"})
        return {"rows": 1}

    async def good_stage(
        session: AsyncSession, config: dict[str, str]
    ) -> dict[str, int]:
        await session.execute(_INSERT, {"stage": "successful-sheet"})
        return {"batches": 1}

    monkeypatch.setattr(fa, "_sync_acidification", bad_stage)
    monkeypatch.setattr(fa, "_sync_fermentation", good_stage)
    async with AsyncSession(
        bind=connection, join_transaction_mode="create_savepoint"
    ) as worker:
        result = await fa.run_fa_sync(["acidification", "fermentation"], worker)

    assert "error" in result["acidification"]
    assert result["fermentation"] == {"batches": 1}
    assert (
        await connection.scalars(text("SELECT stage FROM sheet_workflow_test"))
    ).all() == ["successful-sheet"]


async def test_cancelled_sheet_rolls_back_and_releases_destination_lock(
    db_session: AsyncSession,
    mirror_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    connection = await db_session.connection()
    await connection.execute(
        text("CREATE TEMP TABLE sheet_workflow_test (stage text PRIMARY KEY)")
    )
    written = asyncio.Event()
    lock_probe = text("""
        SELECT pg_try_advisory_xact_lock(hashtextextended(:stage, 0))
    """)
    key = {"stage": "production.feishu_sheet:fa:acidification"}

    async def import_sheet() -> None:
        async with AsyncSession(
            bind=connection, join_transaction_mode="create_savepoint"
        ) as worker:
            async with sheet_sync_transaction(worker, "fa:acidification"):
                await worker.execute(_INSERT, {"stage": "uncommitted"})
                written.set()
                await asyncio.Future()

    task = asyncio.create_task(import_sheet())
    try:
        await asyncio.wait_for(written.wait(), timeout=5)
        async with mirror_session_factory() as observer:
            assert await observer.scalar(lock_probe, key) is False
    finally:
        task.cancel()
        outcomes = await asyncio.gather(task, return_exceptions=True)

    assert isinstance(outcomes[0], asyncio.CancelledError)
    assert not (
        await connection.scalars(text("SELECT stage FROM sheet_workflow_test"))
    ).all()
    async with mirror_session_factory() as observer:
        assert await observer.scalar(lock_probe, key) is True
