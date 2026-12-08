"""Protect both energy card jobs and the callback connection lifecycle."""

import asyncio
import inspect
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import pytest

from app.main import lifespan
from app.modules.energy import scheduler
from app.modules.energy.entry_card_signals import EntryCardStage
from app.modules.energy.ledger_models import EnergyBotConfig


def test_energy_worker_is_started_and_drained_in_the_application_lifespan() -> None:
    source = inspect.getsource(lifespan)
    assert 'energy_cards.run(), name="energy:entry-cards"' in source
    assert "energy_cards.stop()" in source
    assert "[*scheduler_engine_tasks, energy_cards_task]" in source


@pytest.mark.asyncio
async def test_energy_delivery_restarts_the_connection_when_the_app_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    generator = scheduler.EnergyCardWorker()
    monkeypatch.setattr(generator._connection, "aclose", AsyncMock())
    starts = []
    monkeypatch.setattr(
        generator._connection, "start", lambda *args: starts.append(args)
    )
    monkeypatch.setattr(
        type(generator._connection), "running", property(lambda self: True)
    )
    delivery = AsyncMock()
    monkeypatch.setattr(scheduler, "deliver_notifications", delivery)
    monkeypatch.setattr(
        scheduler, "decrypt_secret", lambda encrypted: f"mock-{encrypted}"
    )
    config = EnergyBotConfig(
        definition={
            "app_id": "cli_first",
            "base_url": "https://energy.test",
            "enabled": True,
        },
        encrypted_secret="first",
    )
    monkeypatch.setattr(scheduler, "bot_config", AsyncMock(return_value=config))
    session = AsyncMock()
    await generator._send(session, True)
    await generator._send(session, False)
    config.encrypted_secret = "rotated"
    await generator._send(session, False)
    config.definition = {"enabled": False}
    await generator._send(session, True)
    assert starts == [("cli_first", "mock-first"), ("cli_first", "mock-rotated")]
    assert generator._connection.aclose.await_count == 3
    assert delivery.await_count == 4


@pytest.mark.asyncio
async def test_energy_worker_scans_periodically_without_notifications(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = scheduler.EnergyCardWorker()
    executions = []
    session = AsyncMock()

    @asynccontextmanager
    async def context(*_args: object):
        yield session

    async def execute(_session: object, periodic: bool) -> bool:
        executions.append(periodic)
        if len(executions) == 3:
            worker.stop()
        return len(executions) == 1

    monkeypatch.setattr(scheduler, "SWEEP_INTERVAL_SECONDS", 0.03)
    monkeypatch.setattr(scheduler, "business_activity", context)
    monkeypatch.setattr(scheduler, "async_session_factory", context)
    await asyncio.wait_for(
        worker._run_stage(EntryCardStage.SAVE, execute, timeout=2), timeout=3
    )
    assert executions == [True, False, True]
    assert session.commit.await_count == 3
