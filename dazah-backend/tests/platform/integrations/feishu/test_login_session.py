import asyncio
import ssl
import threading
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from app.platform.integrations.feishu import contact, oauth


async def test_scoped_http_pool(monkeypatch):
    clients = []
    creation_threads = []
    original_init = httpx.AsyncClient.__init__

    def record_init(self, *args, **kwargs):
        creation_threads.append(threading.get_ident())
        original_init(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", record_init)

    async def send(self, request, **kwargs):
        clients.append(self)
        payload = {"code": 0, "data": {"access_token": "fake"}}
        return httpx.Response(200, json=payload, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    cls = oauth.FeishuOAuthClient
    monkeypatch.setattr(cls, "from_settings", lambda: cls("app", "fake", "", ""))
    async with cls.login_session() as login:
        await login.exchange_code("test")
        await login.get_user_info("fake")
    assert clients[0] is clients[1] and clients[0].is_closed
    with pytest.raises(ValueError):
        async with cls.login_session() as other:
            await other.exchange_code("other")
            raise ValueError
    assert clients[2] is not clients[0] and clients[2].is_closed
    assert len(creation_threads) == 2
    assert threading.get_ident() not in creation_threads


async def test_single_lookup_token_and_order(monkeypatch):
    token = AsyncMock(return_value="fake")
    monkeypatch.setattr(contact, "_get_feishu_client", AsyncMock())
    monkeypatch.setattr(contact, "_get_tenant_token", token)
    profile = {"department_ids": ["b", "a", "c"]}
    monkeypatch.setattr(contact, "_fetch_user", AsyncMock(return_value=profile))
    departments = AsyncMock(side_effect=[{"name": "B"}, None, {"name": "C"}])
    monkeypatch.setattr(contact, "_fetch_department", departments)
    result = await contact.get_user_with_departments(
        "u", user_id_type="user_id", app_id="app", app_secret="fake"
    )
    assert result["department_path"] == [{"name": "B"}, {"name": "C"}]
    token.assert_awaited_once()
    assert [c.args[2] for c in departments.await_args_list] == ["b", "a", "c"]


async def test_login_trust_reuse_keeps_custom_ca_and_sessions_isolated(monkeypatch):
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    monkeypatch.setattr(oauth, "_default_trust", None)
    create = Mock(wraps=httpx.create_ssl_context)
    client = Mock()
    monkeypatch.setattr(httpx, "create_ssl_context", create)
    monkeypatch.setattr(httpx, "AsyncClient", client)

    await asyncio.gather(
        *(asyncio.to_thread(oauth._new_login_client) for _ in range(8))
    )
    create.assert_called_once_with(trust_env=False)
    trust = client.call_args.kwargs["verify"]
    assert trust.check_hostname and trust.verify_mode == ssl.CERT_REQUIRED
    assert client.call_count == 8
    assert all(call.kwargs["verify"] is trust for call in client.call_args_list)
    for key in ("SSL_CERT_FILE", "SSL_CERT_DIR"):
        with monkeypatch.context() as patch:
            patch.setenv(key, "custom")
            oauth._new_login_client()
            client.assert_called_with()
