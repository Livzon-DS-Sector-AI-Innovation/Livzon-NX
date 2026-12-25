from unittest.mock import AsyncMock, call

import app.modules.safety.feishu.event_client as ws
from app.core import feishu_worker


async def test_remote_listener(monkeypatch):
    remote = AsyncMock()
    monkeypatch.setattr(feishu_worker, "worker", remote)
    remote.call.return_value = {"connected": True}
    assert (await ws.get_ws_status())["connected"]
    await ws.restart_ws()
    assert remote.call.await_args_list == [
        call("safety.status"),
        call("safety.restart"),
    ]


def test_safety_router_remains_available():
    from app.modules.safety import router
    from app.modules.safety.api import router as api_router

    assert router is api_router
