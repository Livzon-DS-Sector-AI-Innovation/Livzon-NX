"""液体过磅轮询任务已接入仓储调度。"""

from unittest.mock import AsyncMock

import pytest

from app.modules.warehouse import scheduled
from app.modules.warehouse.scheduled import liquid_weigh_poll_task


def test_liquid_weigh_poll_task_is_warehouse_interval() -> None:
    assert liquid_weigh_poll_task.name == "warehouse.liquid_weigh_poll"
    assert liquid_weigh_poll_task.module == "warehouse"
    assert liquid_weigh_poll_task.schedule.interval_seconds == 60


@pytest.mark.asyncio
async def test_liquid_weigh_poll_commits_created_tickets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = AsyncMock()
    session.commit = AsyncMock()

    class SessionCtx:
        async def __aenter__(self):
            return session

        async def __aexit__(self, *args):
            return None

    monkeypatch.setattr(scheduled, "async_session_factory", lambda: SessionCtx())
    monkeypatch.setattr(
        "app.modules.warehouse.liquid_weigh.poll_new_tickets",
        AsyncMock(return_value=2),
    )
    monkeypatch.setattr(
        "app.modules.warehouse.solid_inbound.retry_pending_cards",
        AsyncMock(),
    )
    await scheduled._run_liquid_weigh_poll()
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_liquid_weigh_poll_logs_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class SessionCtx:
        async def __aenter__(self):
            raise RuntimeError("db down")

        async def __aexit__(self, *args):
            return None

    monkeypatch.setattr(scheduled, "async_session_factory", lambda: SessionCtx())
    await scheduled._run_liquid_weigh_poll()
