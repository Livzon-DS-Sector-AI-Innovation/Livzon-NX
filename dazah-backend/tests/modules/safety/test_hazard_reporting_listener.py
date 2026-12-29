import asyncio
from unittest.mock import AsyncMock, Mock, call
from uuid import uuid4

from app.core import feishu_worker
from app.modules.safety.feishu import event_client as shared
from app.modules.safety.feishu.runtime_config import SafetyFeishuConfigError
from app.modules.safety.reporting import feishu, listener
from app.modules.safety.reporting.applications import ReportingApp
from app.shared.feishu_worker import dispatch


async def test_only_expected_application_receives_reporting_events(monkeypatch):
    app = ReportingApp("cli_" + uuid4().hex, uuid4().hex)
    message = AsyncMock()
    card = AsyncMock(return_value={"toast": {"type": "info"}})
    monkeypatch.setattr(feishu, "on_message", message)
    monkeypatch.setattr(feishu, "on_card", card)
    factory = Mock()
    monkeypatch.setattr(listener, "FeishuWsClient", factory)
    listener.make_client(app)
    params = factory.call_args.kwargs
    assert params["use_feishu_proxy"] is True
    incoming = params["other_event_dispatcher"]
    callback = params["card_action_handler"]
    body = {"message": {"chat_type": "p2p"}}
    kind = "im.message.receive_v1"
    event = {
        "header": {"app_id": app.app_id, "event_type": kind, "event_id": "msg1"},
        "event": body,
    }
    await incoming(kind, event)
    await incoming(kind, event)
    await incoming("another", event)
    await incoming(kind, {"event": body})
    await incoming(kind, {**event, "header": {"app_id": "other", "event_type": kind}})
    message.assert_awaited_once_with(body, app)
    assert await callback(event) is None
    card.assert_not_awaited()
    valid = {
        **event,
        "header": {
            "app_id": app.app_id,
            "event_type": "card.action.trigger",
            "event_id": "action1",
        },
    }
    assert await callback(valid) == card.return_value
    assert await callback(valid) is None
    card.assert_awaited_once_with(body, app)
    await callback({**valid, "header": {**valid["header"], "event_id": "action2"}})
    assert card.await_count == 2


async def test_reporting_runs_without_shared_bot_and_reloads_only_on_rotation(
    monkeypatch,
):
    dedicated = ReportingApp("cli_" + uuid4().hex, uuid4().hex)
    rotated = ReportingApp(dedicated.app_id, uuid4().hex)
    selected = AsyncMock(side_effect=[dedicated, dedicated, rotated, None])
    first = Mock(connected=True, running=True, aclose=AsyncMock())
    second = Mock(connected=True, running=True, aclose=AsyncMock())
    factory = Mock(side_effect=[first, second])
    done = asyncio.Event()
    delay = asyncio.sleep

    async def tick(_seconds):
        if selected.await_count == 4:
            done.set()
            await asyncio.Event().wait()
        await delay(0)

    monkeypatch.setattr(shared, "_stop", None)
    monkeypatch.setattr(shared, "_ws_task", None)
    monkeypatch.setattr(shared, "_reporting_task", None)
    monkeypatch.setattr(
        shared,
        "require_safety_feishu_runtime_config",
        AsyncMock(side_effect=SafetyFeishuConfigError("未启用")),
    )
    monkeypatch.setattr(listener, "selected_app", selected)
    monkeypatch.setattr(listener, "make_client", factory)
    monkeypatch.setattr(
        listener,
        "asyncio",
        Mock(create_task=asyncio.create_task, sleep=tick, gather=asyncio.gather),
    )
    poll = AsyncMock(side_effect=asyncio.Event().wait)
    monkeypatch.setattr(feishu, "deliver_pending", poll)
    try:
        await shared.start_ws()
        task = shared._reporting_task
        await asyncio.wait_for(done.wait(), timeout=2)
        await shared.start_ws()
        assert shared._reporting_task is task
        poll.assert_awaited_once()
        assert factory.call_args_list == [call(dedicated), call(rotated)]
        first.start.assert_called_once_with(dedicated.app_id, dedicated.app_secret)
        second.start.assert_called_once_with(rotated.app_id, rotated.app_secret)
        first.aclose.assert_awaited_once()
        second.aclose.assert_awaited_once()
    finally:
        await shared.stop_ws()
    assert task.done() and shared._reporting_task is None


async def test_connection_status_local_and_isolated_worker(monkeypatch):
    monkeypatch.setattr(feishu_worker, "worker", None)
    monkeypatch.setattr(listener, "_client", Mock(connected=True))
    assert await dispatch("safety.reporting.status") == {"connected": True}
    remote = AsyncMock()
    monkeypatch.setattr(feishu_worker, "worker", remote)
    remote.call.side_effect = [{"connected": True}, RuntimeError()]
    assert await listener.is_connected()
    remote.call.assert_awaited_once_with("safety.reporting.status")
    assert not await listener.is_connected()
