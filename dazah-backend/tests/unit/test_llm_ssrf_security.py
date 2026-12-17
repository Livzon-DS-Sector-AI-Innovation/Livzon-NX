"""Provider requests must not send credentials to local or metadata services."""

import asyncio
import socket
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.core.llm import http_security
from app.core.llm.capabilities import probe_api_base_url
from app.core.llm.client import LLMClient, ModelSelection
from app.core.llm.exceptions import LLMConfigError


@pytest.mark.parametrize(
    ("url", "address", "sent"),
    [
        ("https://unapproved.example/v1", "10.0.0.2", False),
        ("https://approved.example/v1", "8.8.8.8", False),
        ("https://approved.example/v1", "10.0.0.2", True),
    ],
)
async def test_internal_agent_profile_masks_payload_and_checks_transport(
    monkeypatch, egress_policy, url, address, sent,
):
    egress_policy.LLM_ALLOWED_PRIVATE_API_ORIGINS = "https://approved.example"
    config = SimpleNamespace(
        api_base_url=url, api_key="synthetic", model_name="internal",
        timeout_seconds=2, temperature=0.0,
    )
    monkeypatch.setattr(
        "app.core.llm.client.get_config", AsyncMock(return_value=config),
    )
    monkeypatch.setattr(
        asyncio.get_running_loop(), "getaddrinfo",
        AsyncMock(return_value=[
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443)),
        ]),
    )
    inner = AsyncMock(return_value=httpx.Response(
        200, json={"choices": [{"message": {"content": "ok"}}]},
    ))

    def client_factory(**kwargs):
        return http_security.provider_client(
            **kwargs, transport=http_security.ProviderTransport(
                httpx.MockTransport(inner), internal_only=kwargs["internal_only"],
            ),
        )

    monkeypatch.setattr("app.core.llm.client.provider_client", client_factory)
    messages = [{"role": "user", "content": (
        '{"employee_name":"synthetic-person","api_key":"synthetic-key",'
        '"request":"邮箱: synthetic-contact@example.org，保留采购状态"}'
    )}]
    selection = ModelSelection(None, internal_only=True)
    if sent:
        assert await LLMClient().chat(messages, model_selection=selection) == "ok"
        payload = inner.await_args.args[0].content.decode()
        assert "synthetic-person" not in payload
        assert "synthetic-key" not in payload
        assert "synthetic-contact" not in payload
        assert "保留采购状态" in payload
    else:
        with pytest.raises(LLMConfigError):
            await LLMClient().chat(messages, model_selection=selection)
        inner.assert_not_awaited()


@pytest.fixture(autouse=True)
def egress_policy(monkeypatch):
    settings = SimpleNamespace(
        LLM_ALLOWED_PRIVATE_API_ORIGINS="",
        FEISHU_HTTPS_PROXY="",
    )
    monkeypatch.setattr(http_security, "get_settings", lambda: settings)
    return settings


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8000",
        "https://169.254.169.254",
        "https://[::1]",
        "https://user:password@example.com",
        "http://example.com",
    ],
)
async def test_probe_rejects_unsafe_target_before_http(url):
    calls = []

    async def handler(request):
        calls.append(request)
        return httpx.Response(200, json={"data": []})

    with pytest.raises(LLMConfigError):
        await probe_api_base_url(
            api_base_url=url,
            api_key="synthetic",
            timeout_seconds=10,
            transport=httpx.MockTransport(handler),
        )
    assert calls == []


@pytest.mark.parametrize(
    "address", ["127.0.0.1", "10.0.0.1", "169.254.169.254", "::1", "::ffff:127.0.0.1"]
)
async def test_dns_answer_cannot_reach_private_targets(monkeypatch, address):
    monkeypatch.setattr(
        asyncio.get_running_loop(),
        "getaddrinfo",
        AsyncMock(
            return_value=[
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443)),
            ]
        ),
    )
    calls = []

    async def handler(request):
        calls.append(request)
        return httpx.Response(200)

    async with http_security.provider_client(
        transport=http_security.ProviderTransport(httpx.MockTransport(handler))
    ) as client:
        with pytest.raises(LLMConfigError):
            await client.get(
                "https://provider.example/models",
                headers={"Authorization": "Bearer synthetic"},
            )
    assert calls == []


async def test_private_http_origin_rejects_public_ip(monkeypatch, egress_policy):
    egress_policy.LLM_ALLOWED_PRIVATE_API_ORIGINS = "http://approved.example"
    monkeypatch.setattr(
        asyncio.get_running_loop(), "getaddrinfo",
        AsyncMock(return_value=[
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 80)),
        ]),
    )
    dispatch = AsyncMock(return_value=httpx.Response(200))
    async with http_security.provider_client(
        transport=http_security.ProviderTransport(httpx.MockTransport(dispatch)),
    ) as client:
        with pytest.raises(LLMConfigError):
            await client.get("http://approved.example/v1")
    dispatch.assert_not_awaited()


async def test_connection_is_pinned_to_validated_ip_with_original_tls_hostname(
    monkeypatch,
):
    dns = AsyncMock(
        return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443))]
    )
    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", dns)
    calls = []

    async def handler(request):
        calls.append(request)
        return httpx.Response(200)

    async with http_security.provider_client(
        transport=http_security.ProviderTransport(httpx.MockTransport(handler))
    ) as client:
        response = await client.get("https://provider.example/models")
    assert response.status_code == 200
    assert calls[0].url.host == "8.8.8.8"
    assert calls[0].headers["Host"] == "provider.example"
    assert calls[0].extensions["sni_hostname"] == "provider.example"
    assert dns.await_count == 1


async def test_private_provider_requires_exact_operational_origin(egress_policy):
    egress_policy.LLM_ALLOWED_PRIVATE_API_ORIGINS = "http://127.0.0.1:11434"
    assert http_security.validate_provider_url("http://127.0.0.1:11434/v1")
    for url in ["http://127.0.0.1:8000/v1", "https://127.0.0.1:11434/v1"]:
        with pytest.raises(LLMConfigError):
            http_security.validate_provider_url(url)
    egress_policy.LLM_ALLOWED_PRIVATE_API_ORIGINS = "http://169.254.169.254"
    with pytest.raises(LLMConfigError):
        http_security.validate_provider_url("http://169.254.169.254")


async def test_redirect_does_not_send_credentials_to_second_target():
    calls = []

    async def handler(request):
        calls.append(request)
        return httpx.Response(307, headers={"location": "http://127.0.0.1/secret"})

    async with http_security.provider_client(
        transport=httpx.MockTransport(handler)
    ) as client:
        response = await client.post(
            "https://provider.example/chat/completions",
            headers={"Authorization": "Bearer synthetic"},
        )
    assert response.status_code == 307
    assert len(calls) == 1


async def test_mixed_public_and_private_dns_answers_fail_before_connect(monkeypatch):
    monkeypatch.setattr(
        asyncio.get_running_loop(),
        "getaddrinfo",
        AsyncMock(
            return_value=[
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", 443)),
            ]
        ),
    )
    send = AsyncMock()
    transport = http_security.ProviderTransport()
    monkeypatch.setattr(transport._inner, "handle_async_request", send)
    async with http_security.provider_client(transport=transport) as client:
        with pytest.raises(LLMConfigError):
            await client.post("https://provider.example/chat/completions")
    send.assert_not_awaited()


def test_provider_client_uses_the_container_egress_proxy(egress_policy):
    egress_policy.FEISHU_HTTPS_PROXY = "http://proxy.example:17890"
    client = http_security.provider_client()
    transport = next(iter(client._mounts.values()))
    proxy_url = transport._pool._proxy_url
    assert proxy_url.host == b"proxy.example"
    assert proxy_url.port == 17890


async def test_invalid_dns_and_timeout_are_sanitized(monkeypatch):
    for error in (OSError("internal sensitive detail"), TimeoutError("sensitive")):
        monkeypatch.setattr(
            asyncio.get_running_loop(), "getaddrinfo", AsyncMock(side_effect=error)
        )
        async with http_security.provider_client() as client:
            with pytest.raises(LLMConfigError) as raised:
                await client.get("https://provider.example/models")
        assert "sensitive" not in str(raised.value)
