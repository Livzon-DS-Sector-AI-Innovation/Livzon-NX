import asyncio
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import httpx
import pytest
import websockets

from app.platform.integrations.feishu import im, ws_client
from app.platform.integrations.feishu.auth import FeishuAuth

PROXY = "http://proxy.example:17890"


@pytest.mark.parametrize(
    ("enabled", "configured", "expected"),
    [(False, PROXY, None), (True, "  ", None), (True, f" {PROXY} ", PROXY)],
)
async def test_feishu_proxy_opt_in_covers_endpoint_socket_and_media(
    monkeypatch: pytest.MonkeyPatch,
    enabled: bool,
    configured: str,
    expected: str | None,
) -> None:
    monkeypatch.setenv("FEISHU_HTTPS_PROXY", configured)
    opened: list[dict[str, object]] = []
    real_client = httpx.AsyncClient

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/callback/ws/endpoint"):
            data = {"URL": "wss://socket.example/ws?service_id=42"}
            return httpx.Response(200, json={"code": 0, "data": data})
        if request.url.path.endswith("/messages/msg/resources/photo"):
            return httpx.Response(200, content=b"photo")
        if request.url.path.endswith("/im/v1/images"):
            return httpx.Response(200, json={"code": 0, "data": {"image_key": "new"}})
        pytest.fail("Unexpected request")

    def open_client(**kwargs: object) -> httpx.AsyncClient:
        opened.append(kwargs)
        return real_client(transport=httpx.MockTransport(respond), trust_env=False)

    monkeypatch.setattr(httpx, "AsyncClient", open_client)
    monkeypatch.setattr(ws_client, "load_feishu_sdk", AsyncMock())
    connect = MagicMock(return_value=AsyncMock())
    monkeypatch.setattr(websockets, "connect", connect)
    monkeypatch.setattr(
        FeishuAuth, "get_tenant_access_token", AsyncMock(return_value="mock")
    )
    app_id, secret = uuid4().hex, uuid4().hex
    client = ws_client.FeishuWsClient(use_feishu_proxy=enabled)
    client._stop = asyncio.Event()
    receive = AsyncMock(side_effect=lambda *_: client.stop())
    monkeypatch.setattr(client, "_receive", receive)
    await asyncio.wait_for(client._run_ws(app_id, secret), timeout=2)
    receive.assert_awaited_once()
    assert receive.await_args is not None
    assert receive.await_args.args[1] == 42
    connect.assert_called_once()
    assert connect.call_args.kwargs.get("proxy", True) == (expected or True)

    data = await im.get_feishu_message_resource(
        tenant_access_token="mock",
        message_id="msg",
        resource_key="photo",
        resource_type="image",
        max_bytes=100,
        use_feishu_proxy=enabled,
    )
    assert data == b"photo"
    key = await im.upload_image_to_feishu(
        data, app_id=app_id, app_secret=secret, use_feishu_proxy=enabled
    )
    assert key == "new"
    assert opened == [
        {"timeout": timeout, **({"proxy": expected} if expected else {})}
        for timeout in (15, 12.0, 30.0)
    ]
