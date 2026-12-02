"""Exercise production Feishu callers using the real adapter with fake I/O."""

import json
from collections.abc import AsyncIterator, Callable
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest

from app.modules.production import production_feishu_api, shift_handover_api
from app.modules.production import production_feishu_client as production
from app.platform.integrations.feishu import bitable_sync_client as transport


@pytest.fixture
async def feishu_http(
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[tuple[list[httpx.Request], list[Callable[..., httpx.Response]]]]:
    requests: list[httpx.Request] = []
    responses: list[Callable[..., httpx.Response]] = []
    tokens: dict[str, str] = {}

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return responses.pop(0)(request)

    async def set_token(key: str, token: str, *, ex: int) -> None:
        tokens[key] = token

    redis = SimpleNamespace(get=AsyncMock(side_effect=tokens.get), set=set_token)
    monkeypatch.setattr(transport, "redis_client", redis)
    monkeypatch.setattr(transport.BitableSyncClient, "_last_request_at", {})
    monkeypatch.setattr(transport.BitableSyncClient, "_rate_locks", {})
    async with httpx.AsyncClient(
        base_url="https://open.feishu.cn/open-apis",
        transport=httpx.MockTransport(handle),
    ) as client:
        monkeypatch.setattr(transport, "_shared_http", lambda: client)
        yield requests, responses


def _payload(body: dict[str, Any], status: int = 200) -> Callable[..., httpx.Response]:
    return lambda _: httpx.Response(status, json=body)


def _token(value: str) -> Callable[..., httpx.Response]:
    return _payload({"code": 0, "tenant_access_token": value, "expire": 7200})


def _success(**data: Any) -> Callable[..., httpx.Response]:
    return _payload({"code": 0, "data": data})


@pytest.mark.asyncio
async def test_record_pagination_preserves_the_provider_cursor_and_order(feishu_http):
    requests, responses = feishu_http
    responses.extend(
        [
            _token("token-first"),
            _success(
                items=[{"record_id": "one"}], has_more=True, page_token="next", total=2
            ),
            _success(items=[{"record_id": "two"}], has_more=False, total=2),
        ]
    )
    client = production.ProductionFeishuClient("test-app", "demo-secret", "demo-base")

    first = await client.list_records("tbl-demo", page_size=1)
    second = await client.list_records(
        "tbl-demo", page_size=1, page_token=first["page_token"]
    )

    assert first["items"] == [{"record_id": "one"}]
    assert first["has_more"] and first["total"] == 2
    assert second["items"] == [{"record_id": "two"}]
    assert dict(requests[1].url.params) == {"page_size": "1"}
    assert dict(requests[2].url.params) == {"page_size": "1", "page_token": "next"}
    assert [json.loads(request.content) for request in requests[1:]] == [{}, {}]
    assert requests[2].extensions["timeout"]["read"] == 30.0


@pytest.mark.asyncio
async def test_credential_rotation_and_fresh_probe_do_not_reuse_old_tokens(feishu_http):
    requests, responses = feishu_http
    responses.extend(
        [
            _token("demo-before"),
            _success(items=[]),
            _token("demo-after"),
            _success(items=[]),
            _token("demo-verified"),
        ]
    )
    await production.ProductionFeishuClient(
        "same-app", "before", "demo-base"
    ).list_tables()
    current = production.ProductionFeishuClient("same-app", "after", "demo-base")
    await current.list_tables()
    await current.check_credentials()

    auth_requests = [r for r in requests if r.url.path.endswith("/internal")]
    assert [json.loads(r.content)["app_secret"] for r in auth_requests] == [
        "before",
        "after",
        "after",
    ]
    reads = [r for r in requests if r.url.path.endswith("/tables")]
    assert [r.headers["authorization"] for r in reads] == [
        "Bearer demo-before",
        "Bearer demo-after",
    ]


@pytest.mark.asyncio
async def test_subscription_retries_token_error_once_but_never_server_errors(
    feishu_http,
):
    requests, responses = feishu_http
    responses.extend(
        [
            _token("demo-old"),
            lambda _: httpx.Response(401, text="upstream response"),
            _token("demo-new"),
            _success(),
            _payload({"code": 1254000, "msg": "sensitive provider diagnostic"}, 503),
        ]
    )
    client = production.ProductionFeishuClient("test-app", "demo-secret", "demo-base")
    assert await client.subscribe()
    with pytest.raises(RuntimeError, match="1254000") as error:
        await client.subscribe()
    assert "sensitive provider diagnostic" not in str(error.value)
    assert [r.headers.get("authorization") for r in requests] == [
        None,
        "Bearer demo-old",
        None,
        "Bearer demo-new",
        "Bearer demo-new",
    ]


@pytest.mark.asyncio
async def test_bad_request_does_not_refresh_credentials(feishu_http):
    requests, responses = feishu_http
    responses.extend(
        [_token("demo"), lambda _: httpx.Response(400, text="provider body")]
    )
    client = production.ProductionFeishuClient("test-app", "demo-secret", "demo-base")

    with pytest.raises(RuntimeError, match="HTTP 400") as error:
        await client.list_records("tbl-demo")

    assert "provider body" not in str(error.value)
    assert len(requests) == 2


@pytest.mark.asyncio
async def test_connectivity_probe_uses_existing_sheet_reader_on_base_error(
    feishu_http, monkeypatch: pytest.MonkeyPatch
):
    _, responses = feishu_http
    responses.extend(
        [_token("demo-token"), _payload({"code": 1254001, "msg": "provider fault"})]
    )
    read_sheet = AsyncMock(return_value=[["example"]])
    monkeypatch.setattr(production_feishu_api, "read_text_sheet", read_sheet)
    body = production_feishu_api.ProductionFeishuConfigUpsert(
        app_id="demo-app",
        app_secret="demo-secret",
        bitable_app_token="sheet",
        table_id="tab",
    )
    result = await production_feishu_api.test_feishu_config(
        body=body, session=AsyncMock()
    )
    data = json.loads(result.body)["data"]
    assert data["ok"]
    assert [step["name"] for step in data["steps"]] == [
        "获取 tenant_access_token",
        "读取电子表格数据",
    ]
    read_sheet.assert_awaited_once_with(
        app_id="demo-app",
        app_secret="demo-secret",
        spreadsheet_token="sheet",
        sheet_id="tab",
        timeout=30,
    )


@pytest.mark.asyncio
async def test_handover_user_search_uses_production_credentials_and_filters_locally(
    feishu_http, monkeypatch: pytest.MonkeyPatch
):
    requests, responses = feishu_http
    responses.extend(
        [
            _token("demo-token"),
            _success(
                items=[
                    {
                        "open_id": "user-one",
                        "name": "示例",
                        "en_name": "Demo",
                        "department_ids": ["A"],
                    },
                    {"open_id": "user-two", "name": "其他"},
                ]
            ),
        ]
    )
    config = SimpleNamespace(
        app_id="test-app", encrypted_app_secret="encrypted", bitable_app_token="base"
    )
    session = AsyncMock()
    session.execute.return_value.scalar_one_or_none = lambda: config
    monkeypatch.setattr(shift_handover_api, "decrypt_secret", lambda _: "demo-secret")

    response = await shift_handover_api.search_users(q="DEMO", session=session)

    assert json.loads(response.body)["data"] == [
        {"id": "user-one", "name": "示例", "department": "A"}
    ]
    assert requests[-1].url.path.endswith("/contact/v3/users")
    assert dict(requests[-1].url.params) == {
        "page_size": "100",
        "department_id_type": "open_department_id",
    }
