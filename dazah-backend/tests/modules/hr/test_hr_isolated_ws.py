from unittest.mock import AsyncMock, call

import app.modules.hr.feishu.ws_client as ws
from app.core import feishu_worker


async def test_remote_listener(monkeypatch):
    remote = AsyncMock()
    monkeypatch.setattr(feishu_worker, "worker", remote)
    remote.call.return_value = {"started": True}
    assert await ws.start_hr_ws_if_configured()
    assert remote.call.await_args_list == [call("hr.restart")]


def test_hr_router_remains_available():
    from app.modules.hr import router
    from app.modules.hr.api import router as api_router

    assert router is api_router
