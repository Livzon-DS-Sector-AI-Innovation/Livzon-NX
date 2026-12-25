from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from app.modules.equipment.feishu import client, handler
from app.platform.integrations.feishu.sdk import load_feishu_sdk


async def test_equipment_builds_independent_clients_and_handler(monkeypatch):
    sdk = await load_feishu_sdk()
    assert isinstance(
        handler.build_equipment_event_handler(), sdk.EventDispatcherHandler
    )
    factory = Mock()
    load = AsyncMock(return_value=factory)
    monkeypatch.setattr(client, "load_feishu_sdk", load)
    config = SimpleNamespace(
        EQUIPMENT_FEISHU_APP_ID=object(), EQUIPMENT_FEISHU_APP_SECRET=object()
    )
    monkeypatch.setattr(client, "settings", config)
    await client.get_equipment_feishu_client()
    config.EQUIPMENT_FEISHU_APP_ID = object()
    await client.get_equipment_feishu_client()
    assert factory.Client.builder.call_count == 2
    factory.Client.builder.return_value.app_id.assert_called_with(
        config.EQUIPMENT_FEISHU_APP_ID
    )
