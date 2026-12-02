"""Production WebSocket grouping, restart, and dispatch boundaries."""

import asyncio
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, call

import pytest

from app.modules.production import ws_client as ws


class _Connection:
    def __init__(
        self,
        *,
        name: str,
        other_event_dispatcher: Any,
        keep_reconnecting: bool,
        acknowledge_after_dispatch: bool,
    ) -> None:
        assert keep_reconnecting and acknowledge_after_dispatch
        self.dispatch = other_event_dispatcher
        self.connected = False
        self.running = False
        self.last_error = None
        self.credentials: tuple[str, str] | None = None

    def start(self, app_id: str, secret: str) -> None:
        self.credentials = app_id, secret
        self.running = True

    async def aclose(self) -> None:
        self.connected = self.running = False


@pytest.fixture
async def connectors(
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[list[_Connection]]:
    monkeypatch.setattr(ws, "_lifecycle_lock", asyncio.Lock())
    monkeypatch.setattr(ws, "_listeners", [])
    monkeypatch.setattr(ws, "_enabled", False)
    monkeypatch.setattr(ws, "_last_error", None)
    connections: list[_Connection] = []

    def make_connection(**options: Any) -> _Connection:
        connection = _Connection(**options)
        connections.append(connection)
        return connection

    monkeypatch.setattr(ws, "FeishuWsClient", make_connection)
    yield connections
    await ws.stop_ws()


def _config(app: str, base: str, secret: str) -> SimpleNamespace:
    return SimpleNamespace(
        app_id=app,
        bitable_app_token=base,
        encrypted_app_secret=secret,
        product_name="same-label",
    )


def _config_db(monkeypatch: pytest.MonkeyPatch, configs: list[SimpleNamespace]) -> None:
    session = AsyncMock()
    session.__aenter__.return_value = session
    session.scalars.return_value.all = lambda: configs
    monkeypatch.setattr(ws, "async_session_factory", lambda: session)
    monkeypatch.setattr(ws, "decrypt_secret", lambda value: value)


async def test_start_groups_bases_by_app_and_restart_closes_previous_connections(
    connectors: list[_Connection], monkeypatch: pytest.MonkeyPatch
) -> None:
    _config_db(
        monkeypatch,
        [
            _config("app-one", "base-a", "demo-one"),
            _config("app-one", "base-b", "demo-one"),
            _config("app-two", "base-c", "demo-two"),
            _config("app-one", "base-a", "demo-one"),
            _config("app-two", "base-a", "demo-two"),
        ],
    )
    subscribe = AsyncMock()
    factory = MagicMock(return_value=SimpleNamespace(subscribe=subscribe))
    monkeypatch.setattr(ws, "ProductionFeishuClient", factory)

    assert await ws.start_ws_from_db() == {
        "enabled": True,
        "connected": False,
        "last_error": None,
    }
    assert factory.call_args_list == [
        call("app-one", "demo-one", "base-a"),
        call("app-one", "demo-one", "base-b"),
        call("app-two", "demo-two", "base-a"),
        call("app-two", "demo-two", "base-c"),
    ]
    assert [item.credentials for item in connectors] == [
        ("app-one", "demo-one"),
        ("app-two", "demo-two"),
    ]
    connectors[0].connected = True
    assert (await ws.get_ws_status())["connected"] is True
    connectors[0].connected = connectors[0].running = False
    assert (await ws.get_ws_status())["last_error"] == "生产飞书长连接已停止重连"

    await ws.restart_ws_from_db()
    assert [item.running for item in connectors] == [False, False, True, True]


async def test_empty_configs_stop_connectors(
    connectors: list[_Connection], monkeypatch: pytest.MonkeyPatch
) -> None:
    _config_db(monkeypatch, [])
    assert await ws.start_ws_from_db() == {
        "enabled": False,
        "connected": False,
        "last_error": "未启用生产飞书多维表格配置",
    }
    assert connectors == []


async def test_credential_conflicts_and_rejected_subscriptions_do_not_block_other_apps(
    connectors: list[_Connection], monkeypatch: pytest.MonkeyPatch
) -> None:
    _config_db(
        monkeypatch,
        [
            _config("conflict", "base-a", "demo-first"),
            _config("conflict", "base-b", "demo-second"),
            _config("working", "base-c", "demo-ok"),
            _config("working", "base-d", "demo-ok"),
        ],
    )
    factory = MagicMock(
        side_effect=[
            SimpleNamespace(
                subscribe=AsyncMock(side_effect=RuntimeError("private diagnostic"))
            ),
            SimpleNamespace(subscribe=AsyncMock()),
        ]
    )
    monkeypatch.setattr(ws, "ProductionFeishuClient", factory)

    status = await ws.start_ws_from_db()

    assert [item.credentials for item in connectors] == [("working", "demo-ok")]
    assert status["last_error"] == "飞书配置异常 1 项，Base 订阅失败 1 项"
    assert factory.call_args_list == [
        call("working", "demo-ok", "base-c"),
        call("working", "demo-ok", "base-d"),
    ]


async def test_listener_validates_source_and_commits_receipt_before_returning(
    connectors: list[_Connection], monkeypatch: pytest.MonkeyPatch
) -> None:
    session = AsyncMock()
    session.__aenter__.return_value = session
    finished: list[str] = []

    async def stage(*args: Any) -> None:
        finished.append("staged")

    async def commit() -> None:
        finished.append("committed")

    session.commit.side_effect = commit
    ingest = AsyncMock(side_effect=stage)
    monkeypatch.setattr(ws, "record_feishu_change", ingest)
    monkeypatch.setattr(ws, "async_session_factory", lambda: session)
    listener = ws._AppListener("app-one", {"base-a"})
    payload = {
        "header": {"app_id": "app-one", "event_id": "notice-one"},
        "event": {"file_token": "base-a", "table_id": "table-1"},
    }
    try:
        await listener.dispatch("other.event", payload)
        await listener.dispatch(
            ws._RECORD_CHANGED,
            {
                **payload,
                "header": {"app_id": "another-app"},
            },
        )
        await listener.dispatch(
            ws._RECORD_CHANGED,
            {
                **payload,
                "event": {**payload["event"], "file_token": "outside-subscription"},
            },
        )
        ingest.assert_not_called()

        await listener.dispatch(ws._RECORD_CHANGED, payload)
        ingest.assert_awaited_once_with(
            session, "app-one", "base-a", "table-1", "notice-one"
        )
        assert finished == ["staged", "committed"]

        session.commit.side_effect = RuntimeError("simulated storage failure")
        with pytest.raises(RuntimeError, match="storage failure"):
            await listener.dispatch(ws._RECORD_CHANGED, payload)
    finally:
        await listener.close()

    await listener.dispatch(ws._RECORD_CHANGED, payload)
    assert ingest.await_count == 2
