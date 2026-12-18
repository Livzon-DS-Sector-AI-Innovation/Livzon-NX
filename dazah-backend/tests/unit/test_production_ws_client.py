"""Production WebSocket grouping, restart, and dispatch boundaries."""

import asyncio
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, call

import pytest

from app.core.config import Settings
from app.modules.production import ipc_photo_config, yield_cards
from app.modules.production import ws_client as ws
from app.modules.production.ipc_photo_config import IpcPhotoFeishuConfig
from app.platform.integrations.feishu.ws_client import CardActionHandler


class _Connection:
    def __init__(
        self,
        *,
        name: str,
        card_action_handler: CardActionHandler,
        other_event_dispatcher: Any,
        keep_reconnecting: bool,
        acknowledge_after_dispatch: bool,
    ) -> None:
        assert keep_reconnecting and acknowledge_after_dispatch
        self.card_action = card_action_handler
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
    monkeypatch.setattr(
        ws,
        "get_settings",
        lambda: SimpleNamespace(
            PRODUCTION_IPC_FEISHU_CHAT_ID="",
            PRODUCTION_IPC_FEISHU_APP_ID="",
            PRODUCTION_IPC_FEISHU_APP_SECRET="",
            EQUIPMENT_FEISHU_WS_ENABLED=False,
        ),
    )
    monkeypatch.setattr(ws, "_lifecycle_lock", asyncio.Lock())
    monkeypatch.setattr(ipc_photo_config, "get_settings", lambda: ws.get_settings())
    monkeypatch.setattr(ws, "_listeners", [])
    monkeypatch.setattr(ws, "_yield_listeners", {})
    monkeypatch.setattr(ws, "_shared_photo_intake", None)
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
    session.scalar.return_value = None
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


async def test_photo_listener_starts_when_production_app_has_no_bases(
    connectors: list[_Connection], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        ws,
        "get_settings",
        lambda: SimpleNamespace(
            PRODUCTION_IPC_FEISHU_CHAT_ID="oc_test",
            PRODUCTION_IPC_FEISHU_APP_ID="",
            PRODUCTION_IPC_FEISHU_APP_SECRET="",
            EQUIPMENT_FEISHU_WS_ENABLED=False,
        ),
    )
    session = AsyncMock()
    session.__aenter__.return_value = session
    session.scalar.return_value = None
    session.scalars.side_effect = [
        SimpleNamespace(all=list),
        [_config("app-one", "spreadsheet-only", "fixture")],
    ]
    monkeypatch.setattr(ws, "async_session_factory", lambda: session)
    monkeypatch.setattr(ws, "decrypt_secret", lambda value: value)
    intake = SimpleNamespace(enqueue=MagicMock(), close=AsyncMock())
    make_intake = MagicMock(return_value=intake)
    monkeypatch.setattr(ws, "IpcPhotoFeishuIntake", make_intake)

    assert (await ws.start_ws_from_db())["enabled"] is True
    make_intake.assert_called_once_with("app-one", "fixture", "oc_test")
    assert [item.credentials for item in connectors] == [("app-one", "fixture")]
    listener = connectors[0]
    event = {"message": {"chat_id": "oc_test"}}
    await listener.dispatch(
        ws._MESSAGE_RECEIVED, {"header": {"app_id": "app-other"}, "event": event}
    )
    intake.enqueue.assert_not_called()
    await listener.dispatch(
        ws._MESSAGE_RECEIVED, {"header": {"app_id": "app-one"}, "event": event}
    )
    intake.enqueue.assert_called_once_with(event)
    await ws.stop_ws()
    intake.close.assert_awaited_once()


@pytest.mark.parametrize(
    ("photo_secret", "expected_error"),
    [
        ("fixture-photo", None),
        ("", "质控照片飞书应用 ID 和密钥需要同时配置"),
    ],
)
async def test_dedicated_photo_app_keeps_bitable_on_its_current_app(
    connectors: list[_Connection],
    monkeypatch: pytest.MonkeyPatch,
    photo_secret: str,
    expected_error: str | None,
) -> None:
    monkeypatch.setattr(
        ws,
        "get_settings",
        lambda: SimpleNamespace(
            PRODUCTION_IPC_FEISHU_CHAT_ID="oc_test",
            PRODUCTION_IPC_FEISHU_APP_ID="app-photo",
            PRODUCTION_IPC_FEISHU_APP_SECRET=photo_secret,
            EQUIPMENT_FEISHU_WS_ENABLED=False,
        ),
    )
    _config_db(monkeypatch, [_config("app-bitable", "base-a", "fixture-base")])
    factory = MagicMock(return_value=SimpleNamespace(subscribe=AsyncMock()))
    monkeypatch.setattr(ws, "ProductionFeishuClient", factory)
    intake = SimpleNamespace(enqueue=MagicMock(), close=AsyncMock())
    make_intake = MagicMock(return_value=intake)
    monkeypatch.setattr(ws, "IpcPhotoFeishuIntake", make_intake)

    status = await ws.start_ws_from_db()

    assert status["last_error"] == expected_error
    factory.assert_called_once_with("app-bitable", "fixture-base", "base-a")
    assert connectors[0].credentials == ("app-bitable", "fixture-base")
    event = {"message": {"chat_id": "oc_test"}}
    await connectors[0].dispatch(
        ws._MESSAGE_RECEIVED, {"header": {"app_id": "app-bitable"}, "event": event}
    )
    intake.enqueue.assert_not_called()

    if expected_error:
        assert len(connectors) == 1
        make_intake.assert_not_called()
    else:
        assert len(connectors) == 2
        assert connectors[1].credentials == ("app-photo", "fixture-photo")
        make_intake.assert_called_once_with("app-photo", "fixture-photo", "oc_test")
        await connectors[1].dispatch(
            ws._MESSAGE_RECEIVED, {"header": {"app_id": "app-photo"}, "event": event}
        )
        intake.enqueue.assert_called_once_with(event)


@pytest.mark.parametrize(
    ("equipment_app", "equipment_enabled", "chat_id", "expected_sharing"),
    [
        ("app-photo", True, "oc_test", True),
        ("different-app", True, "oc_test", False),
        ("app-photo", False, "oc_test", False),
        ("app-photo", True, "invalid-chat", False),
    ],
)
def test_photo_connection_sharing_requires_same_enabled_app_and_valid_group(
    equipment_app: str, equipment_enabled: bool, chat_id: str, expected_sharing: bool
) -> None:
    settings = Settings(
        PRODUCTION_IPC_FEISHU_CHAT_ID=chat_id,
        PRODUCTION_IPC_FEISHU_APP_ID="app-photo",
        PRODUCTION_IPC_FEISHU_APP_SECRET="fixture",
        EQUIPMENT_FEISHU_APP_ID=equipment_app,
        EQUIPMENT_FEISHU_APP_SECRET="fixture",
        EQUIPMENT_FEISHU_WS_ENABLED=equipment_enabled,
    )
    photo = IpcPhotoFeishuConfig("app-photo", chat_id, "fixture")
    assert photo.shares_equipment_connection(settings) is expected_sharing


async def test_shared_photo_app_does_not_start_a_second_connection(
    connectors: list[_Connection], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        ws,
        "get_settings",
        lambda: Settings(
            PRODUCTION_IPC_FEISHU_CHAT_ID="oc_test",
            PRODUCTION_IPC_FEISHU_APP_ID="app-photo",
            PRODUCTION_IPC_FEISHU_APP_SECRET="fixture",
            EQUIPMENT_FEISHU_APP_ID="app-photo",
            EQUIPMENT_FEISHU_APP_SECRET="fixture",
            EQUIPMENT_FEISHU_WS_ENABLED=True,
        ),
    )
    _config_db(monkeypatch, [_config("app-bitable", "base-a", "fixture-base")])
    factory = MagicMock(return_value=SimpleNamespace(subscribe=AsyncMock()))
    monkeypatch.setattr(ws, "ProductionFeishuClient", factory)
    intake = SimpleNamespace(
        route_message=MagicMock(return_value=True), close=AsyncMock()
    )
    make_intake = MagicMock(return_value=intake)
    monkeypatch.setattr(ws, "IpcPhotoFeishuIntake", make_intake)

    status = await ws.restart_ws_from_db()

    assert status["last_error"] is None
    factory.assert_called_once_with("app-bitable", "fixture-base", "base-a")
    assert [item.credentials for item in connectors] == [
        ("app-bitable", "fixture-base")
    ]
    make_intake.assert_called_once_with("app-photo", "fixture", "oc_test")
    payload: dict[str, Any] = {"message": {"chat_id": "oc_test"}}
    assert ws.route_shared_photo_message(payload) is True
    intake.route_message.assert_called_once_with(payload)
    await ws.stop_ws()
    intake.close.assert_awaited_once()
    assert ws.route_shared_photo_message(payload) is False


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


async def test_card_callback_uses_listener_app_and_stops_after_close(
    connectors: list[_Connection], monkeypatch: pytest.MonkeyPatch
) -> None:
    response = {"toast": {"type": "success", "content": "已保存"}}
    callback = AsyncMock(return_value=response)
    monkeypatch.setattr(yield_cards, "handle_callback", callback)
    listener = ws._AppListener("app-one", {"base-a"})
    payload = {"header": {"app_id": "app-one"}, "event": {"action": {}}}
    try:
        assert await connectors[0].card_action(payload) == response
    finally:
        await listener.close()
    assert await connectors[0].card_action(payload) is None
    callback.assert_awaited_once_with("app-one", payload)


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
