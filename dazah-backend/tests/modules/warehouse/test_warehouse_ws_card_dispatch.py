"""仓储飞书事件把卡片回调交给液体和非槽车入库处理。"""

from unittest.mock import AsyncMock

import pytest

from app.modules.warehouse import ws_client


def test_as_int_accepts_digit_strings_and_rejects_bool() -> None:
    assert ws_client._as_int(True) is None
    assert ws_client._as_int(3) == 3
    assert ws_client._as_int("12") == 12
    assert ws_client._as_int("x") is None


@pytest.mark.asyncio
async def test_dispatch_ignores_other_events() -> None:
    await ws_client._dispatch_ws_event("other", {"event": {}})
    await ws_client._dispatch_ws_event(
        "drive.file.bitable_record_changed_v1", {"event": "bad"}
    )


@pytest.mark.asyncio
async def test_card_action_falls_through_to_solid_handler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.modules.warehouse.liquid_weigh.handle_liquid_weigh_card_action",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(
        "app.modules.warehouse.solid_inbound.handle_solid_inbound_card_action",
        AsyncMock(return_value={"toast": {"type": "info", "content": "ok"}}),
    )
    result = await ws_client._handle_card_action({"event": {}})
    assert result == {"toast": {"type": "info", "content": "ok"}}


@pytest.mark.asyncio
async def test_restart_ws_without_credentials_stays_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ws_client, "stop_ws_client", lambda _name: None)
    status = await ws_client.restart_ws_with_config(
        app_id="", app_secret="", app_tokens={}
    )
    assert status is not None
