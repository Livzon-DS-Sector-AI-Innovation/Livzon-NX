from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from redis.exceptions import RedisError

from app.core.database import get_db
from app.modules.agent import runtime_api, runtime_wakeup, worker
from app.platform.identity.deps import require_current_user


@pytest.mark.asyncio
async def test_worker_coalesces_text_hints_after_commit(monkeypatch):
    work = worker.Work(uuid4(), 1)
    factory = MagicMock()
    db = factory.return_value.__aenter__.return_value
    db.begin = MagicMock()
    monkeypatch.setattr(worker, "async_session_factory", factory)
    monkeypatch.setattr(worker, "locked_lease", AsyncMock())
    monkeypatch.setattr(worker, "live_user", AsyncMock())
    monkeypatch.setattr(worker, "record", MagicMock())
    monkeypatch.setattr(worker, "record_progress", MagicMock())
    hints = AsyncMock()
    monkeypatch.setattr(worker, "notify_events", hints)
    await work.publish_progress("plan", "plan", "started", "开始")
    await work.publish_reply_text("第一段")
    await work.publish_reply_text("第二段")
    assert hints.await_count == 2
    db.begin.return_value.__aexit__.side_effect = RuntimeError("rollback")
    with pytest.raises(RuntimeError, match="rollback"):
        await work.publish_progress("plan", "plan", "completed", "结束")
    assert hints.await_count == 2


@pytest.mark.asyncio
async def test_idle_backoff_resets_on_events_and_rechecks_access(monkeypatch):
    run_id = uuid4()
    user = SimpleNamespace(
        id=uuid4(),
        tenant_key="test",
        status="active",
        is_deleted=False,
        session_version=1,
    )
    db = AsyncMock()
    db.get.return_value = user
    db.scalar.return_value = 1
    event = SimpleNamespace(
        id=uuid4(),
        sequence=1,
        created_at=datetime.now(UTC),
        kind="thinking",
        data={},
    )
    db.scalars.side_effect = [[], [], [], [], [event], [], []]
    factory = MagicMock()
    factory.return_value.__aenter__.return_value = db
    monkeypatch.setattr(runtime_api, "async_session_factory", factory)
    run = SimpleNamespace(tenant_id="test", status="running", sequence=1)
    done = SimpleNamespace(status="completed", sequence=1)
    owned = AsyncMock(side_effect=[run] * 7 + [done, HTTPException(403)])
    monkeypatch.setattr(runtime_api, "owned_run", owned)
    wait = AsyncMock()
    monkeypatch.setattr(runtime_api, "wait_for_events", wait)
    app = FastAPI()
    app.include_router(runtime_api.router)
    app.dependency_overrides.update(
        {get_db: lambda: db, require_current_user: lambda: user}
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        path = f"/runs/{run_id}/events"
        response = await client.get(path)
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.text.count("event: thinking") == 1
        assert [call.args[1] for call in wait.await_args_list] == [
            0.25,
            0.5,
            1,
            2,
            0.25,
            0.25,
        ]
        assert db.get.await_count == 7
        assert (await client.get(path)).status_code == 403


@pytest.mark.asyncio
async def test_idle_notifications_are_optional_and_contain_no_payload(monkeypatch):
    run_id = uuid4()
    redis = MagicMock()
    redis.publish = AsyncMock()
    sub = redis.pubsub.return_value.__aenter__.return_value
    sub.subscribe = AsyncMock()
    sub.get_message = AsyncMock(
        side_effect=[{"type": "subscribe"}, {"type": "message"}]
    )
    monkeypatch.setattr(runtime_wakeup, "redis_client", redis)
    await runtime_wakeup.notify_events(run_id)
    await runtime_wakeup.wait_for_events(run_id, 1)
    channel = sub.subscribe.await_args.args[0]
    assert str(run_id) in channel
    redis.publish.assert_awaited_once_with(channel, "1")
    assert sub.get_message.await_count == 2
    redis.publish.side_effect = RedisError()
    sub.subscribe.side_effect = RedisError()
    await runtime_wakeup.notify_events(run_id)
    sleep = AsyncMock()
    monkeypatch.setattr(runtime_wakeup.asyncio, "sleep", sleep)
    await runtime_wakeup.wait_for_events(run_id, 1)
    assert 0 < sleep.await_args.args[0] <= 1
