"""Production connections must stay on a pinned internal transport."""

import asyncio
import json
import socket
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.core.llm import LLMConfigError
from app.core.llm import http_security as net
from app.core.llm.client import LLMClient, ModelSelection, _resolve_config


async def test_internal_client_never_bypasses_dns_pin_using_proxy(monkeypatch):
    monkeypatch.setattr(net, "_egress_proxy", lambda: "http://proxy.invalid:3128")
    async with net.provider_client(internal_only=True) as client:
        assert isinstance(client._transport, net.ProviderTransport)
        assert (
            client._transport_for_url(httpx.URL("https://internal.invalid"))
            is client._transport
        )


@pytest.mark.parametrize(
    "selection",
    [
        ModelSelection("other", internal_only=True, production_insights=True),
        ModelSelection(None, production_insights=True),
    ],
)
async def test_no_override_of_internal_route(monkeypatch, selection):
    fallback = AsyncMock()
    monkeypatch.setattr("app.core.llm.client.get_config", fallback)
    with pytest.raises(LLMConfigError):
        await _resolve_config("text", selection)
    fallback.assert_not_awaited()


@pytest.mark.parametrize(
    "addresses", [[], ["8.8.8.8"], ["10.0.0.1", "8.8.8.8"], ["10.0.0.2"]]
)
async def test_only_internal_pinned_target_no_global_context_or_fallback(
    monkeypatch, addresses
):
    inner = AsyncMock(
        return_value=httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"ok":true}'}}]},
        )
    )

    def factory(**kwargs):
        assert kwargs["internal_only"]
        return net.provider_client(
            **kwargs,
            transport=net.ProviderTransport(
                httpx.MockTransport(inner), internal_only=True
            ),
        )

    settings = SimpleNamespace(
        LLM_ALLOWED_PRIVATE_API_ORIGINS="https://internal.invalid"
    )
    monkeypatch.setattr(net, "get_settings", lambda: settings)
    monkeypatch.setattr(
        asyncio.get_running_loop(),
        "getaddrinfo",
        AsyncMock(
            return_value=[
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443))
                for address in addresses
            ]
        ),
    )
    config = SimpleNamespace(
        api_base_url="https://internal.invalid/v1",
        model_name="synthetic",
        timeout_seconds=2,
        api_key="fixture",
        temperature=0.1,
        custom_context="private extra",
    )
    fallback = AsyncMock()
    monkeypatch.setattr("app.core.llm.client.get_config", fallback)
    monkeypatch.setattr(
        "app.core.llm.client.resolve_production_config", AsyncMock(return_value=config)
    )
    monkeypatch.setattr("app.core.llm.client.provider_client", factory)
    client = LLMClient()
    call = client.chat_json(
        [{"role": "user", "content": "仅检验摘要"}],
        expected_keys=["ok"],
        timeout=1,
        model_selection=ModelSelection(
            None, internal_only=True, production_insights=True
        ),
    )
    if addresses == ["10.0.0.2"]:
        assert await call == {"ok": True}
        request = inner.await_args.args[0]
        assert request.url.host == "10.0.0.2"
        assert request.headers["host"] == "internal.invalid"
        body = json.loads(request.content)
        assert body["model"] == "synthetic"
        assert len(body["messages"]) == 1
        assert "private extra" not in str(body)
    else:
        with pytest.raises(LLMConfigError):
            await call
        inner.assert_not_awaited()
    fallback.assert_not_awaited()


@pytest.mark.parametrize(
    ("plaintext", "allowed"),
    [("sample-value", True), ("", False), (" \t\u3000", False), (None, False)],
)
def test_binding_requires_a_readable_nonblank_credential(
    monkeypatch, plaintext, allowed
):
    from app.core.llm import config, production

    row = config.LLMConfigModel(
        api_base_url="https://approved.invalid/v1",
        model_name="approved-text",
        encrypted_api_key="synthetic",
    )
    settings = SimpleNamespace(
        LLM_ALLOWED_PRIVATE_API_ORIGINS="https://approved.invalid",
        LLM_PRODUCTION_INSIGHTS_TARGET="https://approved.invalid/v1|approved-text",
    )

    def decrypt(value):
        assert value == row.encrypted_api_key
        if plaintext is None:
            raise LLMConfigError("unreadable")
        return plaintext

    monkeypatch.setattr(net, "get_settings", lambda: settings)
    monkeypatch.setattr(production, "get_settings", lambda: settings)
    monkeypatch.setattr(config, "decrypt_api_key", decrypt)
    assert production._eligible(row) is allowed
