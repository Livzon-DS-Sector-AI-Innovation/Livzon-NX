import threading
from types import ModuleType
from unittest.mock import AsyncMock

import pytest

from app.platform.integrations.feishu import notification, sdk
from app.platform.integrations.feishu.event_handler import build_event_handler


async def test_sdk_import_is_off_loop_retriable_and_cached(monkeypatch):
    main = threading.get_ident()
    calls = []
    module = ModuleType("lark_oapi")

    def load(name):
        assert threading.get_ident() != main
        calls.append(name)
        if len(calls) == 1:
            raise ImportError(name)
        return module

    monkeypatch.setattr(sdk, "_sdk", None)
    monkeypatch.setattr(sdk, "import_module", load)
    with pytest.raises(ImportError):
        await sdk.load_feishu_sdk()
    assert await sdk.load_feishu_sdk() is module
    assert await sdk.load_feishu_sdk() is module
    assert calls == ["lark_oapi", "lark_oapi"]


async def test_notification_without_credentials_never_imports_sdk(monkeypatch):
    load = AsyncMock()
    monkeypatch.setattr(notification, "load_feishu_sdk", load)
    with pytest.raises(notification.FeishuCredentialsRequiredError):
        await notification._get_client("", "")
    load.assert_not_awaited()


async def test_bitable_handler_builds_with_real_sdk():
    module = await sdk.load_feishu_sdk()
    assert isinstance(build_event_handler(), module.EventDispatcherHandler)
