from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock

import pytest

from app.platform.integrations.feishu import bitable_sync_client as module
from app.platform.integrations.feishu.auth import FeishuCredentialsRequiredError
from app.platform.integrations.feishu.bitable_sync_client import (
    TOKEN_TTL_SECONDS,
    BitableSyncClient,
)


class FakeRedis:
    def __init__(self: Any) -> None:
        self.values: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    async def get(self: Any, key: str) -> str | None:
        return self.values.get(key)  # type: ignore[no-any-return]

    async def set(self: Any, key: str, value: str, ex: int | None = None) -> bool:
        self.values[key] = value
        if ex is not None:
            self.ttls[key] = ex
        return True


class FakeResponse:
    def __init__(self: Any, body: dict[str, Any], status_code: int = 200) -> None:
        self.body = body
        self.status_code = status_code
        self.headers: dict[str, str] = {}

    def raise_for_status(self: Any) -> None:
        if self.status_code >= 400:
            raise AssertionError("飞书业务错误应在 HTTP 状态检查前转换")
        return None

    def json(self: Any) -> dict[str, Any]:
        return self.body  # type: ignore[no-any-return]


class FakeAsyncClient:
    token_calls = 0
    request_calls: list[tuple[str, str, dict[str, Any] | None]] = []
    request_bodies: list[dict[str, Any] | None] = []
    response_override: FakeResponse | None = None

    def __init__(self: Any, *args: Any, **kwargs: Any) -> None:
        return None

    async def __aenter__(self: Any) -> "FakeAsyncClient":
        return self  # type: ignore[no-any-return]

    async def __aexit__(self: Any, *args: Any) -> None:
        return None

    async def post(
        self: Any, path: str, json: dict[str, Any] | None = None, **kwargs: Any
    ) -> FakeResponse:
        FakeAsyncClient.token_calls += 1
        return FakeResponse({"code": 0, "tenant_access_token": "tenant-token"})

    async def request(
        self: Any,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> FakeResponse:
        FakeAsyncClient.request_calls.append((method, path, params or json))
        FakeAsyncClient.request_bodies.append(json)
        if FakeAsyncClient.response_override is not None:
            return FakeAsyncClient.response_override
        if path.endswith("/tables") and not params.get("page_token"):  # type: ignore[union-attr]
            return FakeResponse(
                {
                    "code": 0,
                    "data": {
                        "items": [{"table_id": "tbl1", "name": "表1"}],
                        "has_more": True,
                        "page_token": "next",
                    },
                }
            )
        if path.endswith("/tables"):
            return FakeResponse(
                {
                    "code": 0,
                    "data": {
                        "items": [{"table_id": "tbl2", "name": "表2"}],
                        "has_more": False,
                    },
                }
            )
        if path.endswith("/records/search"):
            return FakeResponse(
                {
                    "code": 0,
                    "data": {
                        "items": [{"record_id": "rec1", "fields": {"名称": "A"}}],
                        "has_more": False,
                        "total": 1,
                    },
                }
            )
        return FakeResponse({"code": 0, "data": {}})


@pytest.fixture(autouse=True)
def patch_dependencies(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeRedis]:
    fake_redis: Any = FakeRedis()
    FakeAsyncClient.token_calls = 0
    FakeAsyncClient.request_calls = []
    FakeAsyncClient.request_bodies = []
    FakeAsyncClient.response_override = None
    monkeypatch.setattr(module, "redis_client", fake_redis)
    monkeypatch.setattr(module.httpx, "AsyncClient", FakeAsyncClient)  # type: ignore[attr-defined]
    # 共享连接池会缓存 fake 客户端实例；进出用例都清空，防止带出文件外
    module._shared_http_client = None
    yield fake_redis
    module._shared_http_client = None


def test_shared_http_uses_feishu_proxy_when_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    class FakeClient:
        is_closed = False

        def __init__(self, **kwargs: object) -> None:
            captured.update(kwargs)

    monkeypatch.setenv("FEISHU_HTTPS_PROXY", "http://proxy.example:17890")
    monkeypatch.setattr(module.httpx, "AsyncClient", FakeClient)
    module._shared_http_client = None
    module._shared_http()
    assert captured["proxy"] == "http://proxy.example:17890"
    module._shared_http_client = None


@pytest.mark.asyncio
async def test_tenant_token_is_cached_for_90_minutes(
    patch_dependencies: FakeRedis,
) -> None:
    client = BitableSyncClient(
        app_id="cli_123",
        app_secret="secret",
        app_token="base_token",
    )

    first = await client.get_tenant_access_token()
    second = await client.get_tenant_access_token()

    assert first == "tenant-token"
    assert second == "tenant-token"
    assert FakeAsyncClient.token_calls == 1
    assert list(patch_dependencies.ttls.values()) == [TOKEN_TTL_SECONDS]
    assert all(
        key.startswith("warehouse:feishu:tenant_token:") and "secret" not in key
        for key in patch_dependencies.ttls
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(("expire", "ttl"), [(120, 60), (15, 1)])
async def test_tenant_token_cache_expires_before_provider_token(
    patch_dependencies: FakeRedis,
    monkeypatch: pytest.MonkeyPatch,
    expire: int,
    ttl: int,
) -> None:
    token_response = FakeResponse(
        {"code": 0, "tenant_access_token": "demo", "expire": expire}
    )
    monkeypatch.setattr(FakeAsyncClient, "post", AsyncMock(return_value=token_response))
    client = BitableSyncClient(app_id="app", app_secret="secret", app_token="base")

    assert await client.get_tenant_access_token() == "demo"
    assert list(patch_dependencies.ttls.values()) == [ttl]


@pytest.mark.asyncio
async def test_transport_rejects_missing_explicit_credentials_before_auth() -> None:
    client = BitableSyncClient(app_id="", app_secret="", app_token="base_token")

    with pytest.raises(FeishuCredentialsRequiredError) as raised:
        await client.get_tenant_access_token()

    assert raised.value.status_code == 503
    assert FakeAsyncClient.token_calls == 0


@pytest.mark.asyncio
async def test_tenant_token_force_refresh_overwrites_cache() -> None:
    client = BitableSyncClient(
        app_id="cli_123",
        app_secret="secret",
        app_token="base_token",
    )

    await client.get_tenant_access_token()
    await client.get_tenant_access_token(force_refresh=True)

    assert FakeAsyncClient.token_calls == 2


@pytest.mark.asyncio
async def test_tenant_token_cache_changes_when_secret_changes() -> None:
    first_client = BitableSyncClient(
        app_id="cli_123",
        app_secret="old-secret",
        app_token="base_token",
    )
    second_client = BitableSyncClient(
        app_id="cli_123",
        app_secret="new-secret",
        app_token="base_token",
    )

    await first_client.get_tenant_access_token()
    await second_client.get_tenant_access_token()

    assert FakeAsyncClient.token_calls == 2


@pytest.mark.asyncio
async def test_list_tables_reads_all_pages() -> None:
    client = BitableSyncClient(
        app_id="cli_123",
        app_secret="secret",
        app_token="base_token",
    )

    tables = await client.list_tables()

    assert [item["table_id"] for item in tables] == ["tbl1", "tbl2"]


@pytest.mark.asyncio
@pytest.mark.parametrize("cursor", [None, "same-page"])
async def test_metadata_pagination_requires_an_advancing_cursor(
    cursor: str | None,
) -> None:
    FakeAsyncClient.response_override = FakeResponse(
        {"code": 0, "data": {"items": [], "has_more": True, "page_token": cursor}}
    )
    client = BitableSyncClient(app_id="test-app", app_secret="secret", app_token="base")

    with pytest.raises(module.FeishuBitableError, match="分页游标无效"):
        await client.list_fields("table")

    assert len(FakeAsyncClient.request_calls) == (1 if cursor is None else 2)


@pytest.mark.asyncio
async def test_feishu_http_error_preserves_business_message() -> None:
    FakeAsyncClient.response_override = FakeResponse(
        {"code": 1254040, "msg": "app_token invalid: synthetic-base"},
        status_code=400,
    )
    client = BitableSyncClient(
        app_id="cli_123",
        app_secret="secret",
        app_token="synthetic-base",
    )

    with pytest.raises(RuntimeError, match="app_token invalid") as raised:
        await client.list_tables()

    assert "synthetic-base" not in str(raised.value)
    assert FakeAsyncClient.token_calls == 1
    assert len(FakeAsyncClient.request_calls) == 1


@pytest.mark.asyncio
async def test_transport_does_not_include_full_error_payload() -> None:
    FakeAsyncClient.response_override = FakeResponse(
        {"code": 1254040, "data": {"tenant_access_token": "synthetic-response-token"}},
        status_code=400,
    )
    client = BitableSyncClient(app_id="app", app_secret="secret", app_token="base")

    with pytest.raises(RuntimeError, match="1254040") as raised:
        await client.list_tables()

    assert "synthetic-response-token" not in str(raised.value)


@pytest.mark.asyncio
async def test_invalid_access_token_forces_one_token_refresh() -> None:
    FakeAsyncClient.response_override = FakeResponse(
        {"code": 99991663, "msg": "Invalid access token for authorization."},
        status_code=400,
    )
    client = BitableSyncClient(
        app_id="cli_123",
        app_secret="secret",
        app_token="base_token",
    )

    with pytest.raises(RuntimeError, match="Invalid access token"):
        await client.list_tables()

    assert FakeAsyncClient.token_calls == 2
    assert len(FakeAsyncClient.request_calls) == 2


@pytest.mark.asyncio
async def test_search_records_returns_raw_items() -> None:
    client = BitableSyncClient(
        app_id="cli_123",
        app_secret="secret",
        app_token="base_token",
    )

    result = await client.search_records("tbl1")

    assert result["items"] == [{"record_id": "rec1", "fields": {"名称": "A"}}]
    assert result["total"] == 1


@pytest.mark.asyncio
async def test_search_records_sends_pagination_in_query_params() -> None:
    client = BitableSyncClient(
        app_id="cli_123",
        app_secret="secret",
        app_token="base_token",
    )

    await client.search_records("tbl1", page_size=500, page_token="next-page")

    method, path, params = FakeAsyncClient.request_calls[-1]
    assert method == "POST"
    assert path.endswith("/records/search")
    assert params == {"page_size": 500, "page_token": "next-page"}
    assert FakeAsyncClient.request_bodies[-1] == {}
