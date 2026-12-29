"""飞书 WebSocket 长连接客户端测试：生命周期、URL 获取、重连、事件分发。"""

import asyncio
import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.platform.integrations.feishu import ws_client as svc


def _client(**kw: Any) -> svc.FeishuWsClient:
    return svc.FeishuWsClient(**kw)


# ── start_ws_client / stop_ws_client ────────────────────


def test_start_ws_client_no_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = MagicMock()
    settings.FEISHU_APP_ID = ""
    settings.FEISHU_APP_SECRET = ""
    monkeypatch.setattr("app.core.config.get_settings", lambda: settings)
    svc.start_ws_client()  # 空凭据 → 跳过（不启动线程）
    assert "feishu-ws" not in svc._ws_threads


def test_start_and_stop_ws_client_named(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = MagicMock()
    settings.FEISHU_APP_ID = "cli_x"
    settings.FEISHU_APP_SECRET = "sec"
    monkeypatch.setattr("app.core.config.get_settings", lambda: settings)
    thread_mock = MagicMock()
    monkeypatch.setattr(svc.threading, "Thread", lambda *a, **kw: thread_mock)
    svc.start_ws_client(app_id="a", app_secret="b", name="test-ws")
    thread_mock.start.assert_called_once()
    assert "test-ws" in svc._ws_threads

    svc.stop_ws_client("test-ws")
    assert "test-ws" not in svc._ws_threads
    assert "test-ws" not in svc._stop_flags

    # 停止全部
    svc._stop_flags["w1"] = MagicMock()
    svc._stop_flags["w2"] = MagicMock()
    svc._ws_threads["w1"] = MagicMock()
    svc.stop_ws_client()  # name=None → 停止所有
    assert not svc._ws_threads and not svc._stop_flags


# ── FeishuWsClient 生命周期 ─────────────────────────────


@pytest.mark.asyncio
async def test_client_start_stop_no_creds() -> None:
    client = _client(name="test")
    client.start("", "")  # 空凭据 → 跳过
    assert client._task is None
    assert client.running is False
    client.stop()  # 无 _stop 时不报错


@pytest.mark.asyncio
async def test_client_start_creates_task() -> None:
    client = _client(name="test")
    client._run_ws = AsyncMock()  # type: ignore[method-assign]
    client.start("a", "b")
    assert client._task is not None
    assert client.running is True
    client.stop()
    await asyncio.sleep(0)  # 让任务感知 stop
    client._task.cancel()
    try:
        await client._task
    except (asyncio.CancelledError, Exception):  # noqa: BLE001
        pass


@pytest.mark.asyncio
async def test_client_close_waits_for_receive_loop_cleanup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _client(name="test")
    started = asyncio.Event()
    cleaned_up = asyncio.Event()

    async def receiver(app_id: str, app_secret: str) -> None:
        try:
            started.set()
            await asyncio.Future()
        finally:
            cleaned_up.set()

    monkeypatch.setattr(client, "_run_ws", receiver)
    client.start("app", "mock")
    await started.wait()
    await client.aclose()
    assert cleaned_up.is_set()
    assert not client.running


# ── _get_ws_url ────────────────────────────────────────


@pytest.mark.asyncio
async def test_get_ws_url_success(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(name="t")
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {
        "code": 0,
        "data": {
            "URL": "wss://example.com/ws?service_id=12345",
            "ClientConfig": {"PingInterval": 120},
        },
    }
    http = AsyncMock()
    http.post = AsyncMock(return_value=resp)
    cm = AsyncMock()
    cm.__aenter__ = AsyncMock(return_value=http)
    cm.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(svc.httpx, "AsyncClient", lambda **kw: cm)

    url, service_id = await client._get_ws_url("a", "b")
    assert url == "wss://example.com/ws?service_id=12345"
    assert service_id == 12345
    assert client._ping_interval == 120


@pytest.mark.asyncio
async def test_get_ws_url_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(name="t")
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"code": 999, "msg": "bad credentials"}
    http = AsyncMock()
    http.post = AsyncMock(return_value=resp)
    cm = AsyncMock()
    cm.__aenter__ = AsyncMock(return_value=http)
    cm.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(svc.httpx, "AsyncClient", lambda **kw: cm)
    assert await client._get_ws_url("a", "b") == (None, 0)

    # 非 200 状态码
    resp.status_code = 500
    assert await client._get_ws_url("a", "b") == (None, 0)


# ── _run_ws 重连逻辑 ────────────────────────────────────


@pytest.mark.asyncio
async def test_run_ws_url_failure_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _client(name="t")
    client._stop = asyncio.Event()
    calls = 0

    async def _fail_url(app_id: str, app_secret: str) -> tuple[str | None, int]:
        nonlocal calls
        calls += 1
        if calls > 3:
            pytest.fail("Endpoint retries must stop after three failures")
        return None, 0

    monkeypatch.setattr(client, "_get_ws_url", _fail_url)
    monkeypatch.setattr(svc.asyncio, "sleep", AsyncMock())
    await client._run_ws("a", "b")
    assert calls == 3


async def test_persistent_connection_retries_endpoint_with_capped_backoff(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _client(keep_reconnecting=True)
    client._stop = asyncio.Event()
    sleep = AsyncMock()
    request_url = AsyncMock(side_effect=[(None, 0)] * 5 + [asyncio.CancelledError()])
    monkeypatch.setattr(client, "_get_ws_url", request_url)
    monkeypatch.setattr(svc.asyncio, "sleep", sleep)

    await client._run_ws("app", "demo-secret")

    assert request_url.await_count == 6
    assert [invocation.args[0] for invocation in sleep.await_args_list] == [
        10,
        20,
        40,
        60,
        60,
    ]
    assert client.last_error == "飞书 WS 端点不可用"


async def test_connected_status_tracks_the_socket_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Keep the cold SDK import outside the socket-state timeout.
    await svc.load_feishu_sdk()
    monkeypatch.setenv("FEISHU_HTTPS_PROXY", "http://proxy.invalid:8080")
    client = _client(name="test")
    active = asyncio.Event()

    async def receive(*args: Any) -> None:
        active.set()
        await asyncio.Future()

    monkeypatch.setattr(
        client, "_get_ws_url", AsyncMock(return_value=("wss://example.com", 1))
    )
    monkeypatch.setattr(client, "_receive", receive)
    connect = MagicMock(return_value=AsyncMock())
    monkeypatch.setattr(svc.websockets, "connect", connect)

    client.start("app", "demo-secret")
    try:
        assert not client.connected
        await asyncio.wait_for(active.wait(), timeout=1)
        assert client.connected
        connect.assert_called_once()
        assert connect.call_args.kwargs["proxy"] is True
    finally:
        await client.aclose()
    assert not client.connected and not client.running


def _record_change_frame() -> bytes:
    from lark_oapi.ws.const import HEADER_TYPE
    from lark_oapi.ws.enum import FrameType, MessageType
    from lark_oapi.ws.pb.pbbp2_pb2 import Frame

    frame = Frame()
    frame.SeqID = 1
    frame.LogID = 2
    frame.service = 3
    frame.method = FrameType.DATA.value
    header = frame.headers.add()
    header.key = HEADER_TYPE
    header.value = MessageType.EVENT.value
    frame.payload = json.dumps(
        {
            "header": {
                "event_type": "drive.file.bitable_record_changed_v1",
                "app_id": "demo-app",
            },
            "event": {"file_token": "demo-base", "table_id": "demo-table"},
        }
    ).encode("utf-8")
    return frame.SerializeToString()


async def test_native_frame_acknowledges_and_dispatches_record_change() -> None:
    from lark_oapi.ws.pb.pbbp2_pb2 import Frame

    delivered = asyncio.Event()

    async def dispatch(event_type: str, envelope: dict[str, Any]) -> None:
        assert event_type == "drive.file.bitable_record_changed_v1"
        assert envelope["header"]["app_id"] == "demo-app"
        assert envelope["event"]["table_id"] == "demo-table"
        delivered.set()

    ws = AsyncMock()
    client = _client(other_event_dispatcher=dispatch)

    await client._handle_frame(ws, _record_change_frame())

    reply = Frame()
    reply.ParseFromString(ws.send.await_args.args[0])
    assert json.loads(reply.payload) == {"code": 200}
    await asyncio.wait_for(delivered.wait(), timeout=1)


@pytest.mark.parametrize(("storage_failed", "code"), [(False, 200), (True, 500)])
async def test_native_frame_acknowledges_durable_dispatch_result(
    storage_failed: bool, code: int
) -> None:
    from lark_oapi.ws.pb.pbbp2_pb2 import Frame

    started, release = asyncio.Event(), asyncio.Event()

    async def dispatch(event_type: str, envelope: dict[str, Any]) -> None:
        started.set()
        await release.wait()
        if storage_failed:
            raise RuntimeError("simulated storage failure")

    ws = AsyncMock()
    client = _client(other_event_dispatcher=dispatch, acknowledge_after_dispatch=True)
    receiver = asyncio.create_task(client._handle_frame(ws, _record_change_frame()))
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
        ws.send.assert_not_awaited()
    finally:
        release.set()
        await receiver

    reply = Frame()
    reply.ParseFromString(ws.send.await_args.args[0])
    assert json.loads(reply.payload) == {"code": code}


@pytest.mark.asyncio
async def test_run_ws_connection_closed_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _client(name="t")
    client._stop = asyncio.Event()
    monkeypatch.setattr(client, "_get_ws_url", AsyncMock(return_value=("wss://x", 1)))
    monkeypatch.setattr(svc.asyncio, "sleep", AsyncMock())

    connect_count = 0

    def _connect(*a: Any, **kw: Any) -> Any:
        nonlocal connect_count
        connect_count += 1
        cm = AsyncMock()
        exc = svc.websockets.exceptions.ConnectionClosed(
            MagicMock(), MagicMock(), MagicMock()
        )
        cm.__aenter__ = AsyncMock(side_effect=exc)
        cm.__aexit__ = AsyncMock(return_value=False)
        return cm

    monkeypatch.setattr(svc.websockets, "connect", _connect)
    await client._run_ws("a", "b")
    assert connect_count == 3


# ── 默认事件分发器 ──────────────────────────────────────


@pytest.mark.asyncio
async def test_default_dispatcher_routes_message_events(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.platform.integrations.feishu.event_handler as real_eh

    # 非消息事件 → 直接返回
    await svc._default_other_event_dispatcher("other.event", {})

    # 消息事件 + 无 raw handler → 静默跳过
    monkeypatch.delattr(real_eh, "_on_message_receive_raw", raising=False)
    await svc._default_other_event_dispatcher("im.message.receive_v1", {})

    # 消息事件 + raw handler → 被调用
    called: list[Any] = []

    async def _raw(event: Any) -> None:
        called.append(event)

    monkeypatch.setattr(real_eh, "_on_message_receive_raw", _raw, raising=False)
    await svc._default_other_event_dispatcher("im.message.receive_v1", {"k": 1})
    assert called == [{"k": 1}]

    # raw handler 抛异常 → 被捕获
    async def _boom(event: Any) -> None:
        raise RuntimeError("handler down")

    monkeypatch.setattr(real_eh, "_on_message_receive_raw", _boom, raising=False)
    await svc._default_other_event_dispatcher("im.message.receive_v1", {})  # 不抛
