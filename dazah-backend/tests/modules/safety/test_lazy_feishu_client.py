from unittest.mock import AsyncMock

import pytest

from app.modules.safety.feishu import client


async def test_disabled_safety_app_skips_sdk(monkeypatch):
    load = AsyncMock()
    monkeypatch.setattr(client, "load_feishu_sdk", load)
    monkeypatch.setattr(
        client,
        "require_safety_feishu_runtime_config",
        AsyncMock(side_effect=client.SafetyFeishuConfigError("disabled")),
    )
    for call in (client.get_safety_feishu_client, client.get_safety_tenant_token):
        with pytest.raises(client.SafetyFeishuConfigError):
            await call()
    load.assert_not_awaited()
