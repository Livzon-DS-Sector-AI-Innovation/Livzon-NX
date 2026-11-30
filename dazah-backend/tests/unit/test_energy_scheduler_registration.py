"""Protect both energy card jobs and the callback connection lifecycle."""

import inspect
from unittest.mock import AsyncMock

import pytest

from app.main import lifespan
from app.modules.energy import scheduler
from app.modules.energy.ledger_models import EnergyBotConfig
from app.platform.scheduler import SchedulerRegistry


def test_energy_jobs_are_registered_and_connection_is_closed_on_shutdown() -> None:
    source = inspect.getsource(lifespan)
    registry = SchedulerRegistry()
    registry.register_generator(scheduler.EnergyNotificationDeliveryGenerator())
    registry.register_generator(scheduler.EnergyEntryCollectionGenerator())
    assert "register_generator(energy_notification_delivery)" in source
    assert "register_generator(EnergyEntryCollectionGenerator())" in source
    assert "await energy_notification_delivery.aclose()" in source


@pytest.mark.asyncio
async def test_energy_delivery_restarts_the_connection_when_the_app_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    generator = scheduler.EnergyNotificationDeliveryGenerator()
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
    await generator.execute_one(session, "outbox")
    await generator.execute_one(session, "outbox")
    config.encrypted_secret = "rotated"
    await generator.execute_one(session, "outbox")
    config.definition = {"enabled": False}
    await generator.execute_one(session, "outbox")
    assert starts == [("cli_first", "mock-first"), ("cli_first", "mock-rotated")]
    assert generator._connection.aclose.await_count == 3
    assert delivery.await_count == 4
