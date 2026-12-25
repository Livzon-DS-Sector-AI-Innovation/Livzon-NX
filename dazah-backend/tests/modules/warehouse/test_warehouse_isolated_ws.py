from unittest.mock import AsyncMock, call

import app.modules.warehouse.ws_client as ws
from app.core import feishu_worker


async def test_remote_listener(monkeypatch):
    remote = AsyncMock()
    monkeypatch.setattr(feishu_worker, "worker", remote)
    remote.call.return_value = {"connected": True}
    assert (await ws.get_ws_status()).connected
    assert (await ws.restart_ws_from_db()).connected
    await ws.stop_ws()
    assert remote.call.await_args_list == [
        call("warehouse.status"),
        call("warehouse.restart"),
        call("warehouse.stop"),
    ]


def test_warehouse_router_remains_available():
    from app.modules.warehouse import router
    from app.modules.warehouse.api import router as api_router

    assert router is api_router
