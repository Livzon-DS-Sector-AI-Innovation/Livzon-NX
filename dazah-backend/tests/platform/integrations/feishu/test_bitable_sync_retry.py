"""飞书同步客户端 Retry-After 兼容性测试。

- 数字 Retry-After 按其值退避
- 非数字 Retry-After（HTTP 日期格式 / 非法值）回退指数退避，不抛异常
全部使用 fake HTTP 响应与 mock sleep，不访问真实飞书服务与 Redis。
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest

from app.platform.integrations.feishu import bitable_sync_client as feishu_client_module
from app.platform.integrations.feishu.bitable_sync_client import BitableSyncClient


class _FakeResponse:
    def __init__(self, status_code: int, headers: dict[str, str] | None = None):
        self.status_code = status_code
        self.headers = headers or {}
        self._payload: dict[str, Any] = {"code": 0, "data": {"ok": True}}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            request = httpx.Request("POST", "http://test")
            response = httpx.Response(self.status_code, request=request)
            raise httpx.HTTPStatusError(
                f"HTTP {self.status_code}", request=request, response=response
            )

    def json(self) -> dict[str, Any]:
        return self._payload


class _FakeAsyncClient:
    def __init__(self, queue: list[Any]):
        self._queue = queue
        self.calls = 0

    async def __aenter__(self) -> _FakeAsyncClient:
        return self

    async def __aexit__(self, *args: object) -> bool:
        return False

    async def request(self, method: str, path: str, **kwargs: Any) -> Any:
        self.calls += 1
        item = self._queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture(autouse=True)
def _reset_rate_limiter_state() -> Iterator[None]:
    BitableSyncClient._rate_locks.clear()
    BitableSyncClient._last_request_at.clear()
    # 重置共享连接池，避免测试内 monkeypatch 的 fake 客户端泄漏到其他用例；
    # teardown 再清一次，防止本文件最后一个用例缓存的 fake 带出文件外
    feishu_client_module._shared_http_client = None
    yield
    feishu_client_module._shared_http_client = None


class _CodedResponse(_FakeResponse):
    """携带飞书业务码的 200 响应，用于覆盖 code != 0 的重试边界。"""

    def __init__(self, code: int, msg: str):
        super().__init__(200)
        self._payload = {"code": code, "msg": msg, "data": {}}


def _setup_retry_env(
    monkeypatch: pytest.MonkeyPatch, queue: list[Any]
) -> tuple[list[_FakeAsyncClient], AsyncMock, BitableSyncClient]:
    """与既有 Retry-After 用例相同的 mock 环境：fake HTTP + mock sleep。"""
    sleep_mock = AsyncMock()
    monkeypatch.setattr(
        feishu_client_module,
        "asyncio",
        SimpleNamespace(sleep=sleep_mock, Lock=asyncio.Lock),
    )
    monkeypatch.setattr(feishu_client_module, "redis_client", SimpleNamespace())
    created: list[_FakeAsyncClient] = []

    def factory(**kwargs: Any) -> _FakeAsyncClient:
        client = _FakeAsyncClient(queue)
        created.append(client)
        return client

    monkeypatch.setattr(feishu_client_module.httpx, "AsyncClient", factory)
    client = BitableSyncClient(app_id="app", app_secret="secret", app_token="base-x")
    client.get_tenant_access_token = AsyncMock(return_value="token")
    return created, sleep_mock, client


def _backoff_delays(sleep_mock: AsyncMock, min_delay: float) -> list[float]:
    return [
        call.args[0]
        for call in sleep_mock.await_args_list
        if call.args and call.args[0] >= min_delay
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("code", "msg"),
    [
        (1254045, "Data not ready, please try again later"),
        (1254042, "Data not ready, please try again later"),
    ],
)
async def test_data_not_ready_is_retried(
    monkeypatch: pytest.MonkeyPatch, code: int, msg: str
) -> None:
    """飞书 bitable "Data not ready" 为索引瞬时未就绪：码或文案命中都应重试。"""
    queue: list[Any] = [_CodedResponse(code, msg), _FakeResponse(200)]
    created, sleep_mock, client = _setup_retry_env(monkeypatch, queue)

    result = await client.request(
        "POST", "/bitable/v1/apps/base-x/tables/t/records/search"
    )

    assert result == {"ok": True}
    assert sum(c.calls for c in created) == 2
    token_requests = client.get_tenant_access_token.await_args_list
    assert [request.kwargs["force_refresh"] for request in token_requests] == [
        False,
        False,
    ]
    retry_delays = _backoff_delays(sleep_mock, 1.0)
    assert len(retry_delays) == 1
    assert retry_delays[0] < 1.31  # 首轮指数退避 1s + 随机抖动上限


@pytest.mark.asyncio
async def test_http_retry_does_not_consume_the_tenant_auth_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queue = [
        _FakeResponse(503),
        _CodedResponse(99991665, "Expired"),
        _FakeResponse(200),
    ]
    _, _, client = _setup_retry_env(monkeypatch, queue)

    assert await client.request("GET", "/bitable/v1/apps/base/tables") == {"ok": True}
    token_requests = client.get_tenant_access_token.await_args_list
    assert [request.kwargs["force_refresh"] for request in token_requests] == [
        False,
        False,
        True,
    ]


@pytest.mark.asyncio
async def test_other_bitable_error_not_retried(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """其余业务码不属于可重试边界，立即失败不拖慢同步轮次。"""
    queue: list[Any] = [
        _CodedResponse(1254040, "Not Found"),
        _FakeResponse(200),
    ]
    created, sleep_mock, client = _setup_retry_env(monkeypatch, queue)

    with pytest.raises(RuntimeError, match="Not Found"):
        await client.request("POST", "/bitable/v1/apps/base-x/tables/t/records/search")

    assert sum(c.calls for c in created) == 1
    assert _backoff_delays(sleep_mock, 1.0) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("retry_after_header", "min_delay"),
    [
        ("7", 7.0),
        ("Mon, 29 Aug 2026 00:00:00 GMT", 1.0),
        ("not-a-number", 1.0),
        ("", 1.0),
    ],
)
async def test_retry_after_header_handling(
    monkeypatch: pytest.MonkeyPatch, retry_after_header: str, min_delay: float
) -> None:
    """Retry-After 数字照用；非数字回退指数退避而非请求失败。"""
    sleep_mock = AsyncMock()
    monkeypatch.setattr(
        feishu_client_module,
        "asyncio",
        SimpleNamespace(sleep=sleep_mock, Lock=asyncio.Lock),
    )
    monkeypatch.setattr(feishu_client_module, "redis_client", SimpleNamespace())
    created: list[_FakeAsyncClient] = []
    # 队列对象在多次重试间共享（每次 attempt 都会新建 AsyncClient）
    queue: list[Any] = [
        _FakeResponse(502, {"Retry-After": retry_after_header}),
        _FakeResponse(200),
    ]

    def factory(**kwargs: Any) -> _FakeAsyncClient:
        client = _FakeAsyncClient(queue)
        created.append(client)
        return client

    monkeypatch.setattr(feishu_client_module.httpx, "AsyncClient", factory)

    client = BitableSyncClient(app_id="app", app_secret="secret", app_token="base-x")
    client.get_tenant_access_token = AsyncMock(return_value="token")

    result = await client.request(
        "POST", "/bitable/v1/apps/base-x/tables/t/records/search"
    )

    assert result == {"ok": True}
    assert sum(c.calls for c in created) == 2
    # sleep 调用中既有 QPS 限速等待（~0.2s）也有退避；按退避基准值筛选
    retry_delays = [
        call.args[0]
        for call in sleep_mock.await_args_list
        if call.args and call.args[0] >= min_delay
    ]
    assert len(retry_delays) == 1
    assert retry_delays[0] < min_delay + 0.31  # 基础值 + 随机抖动上限


class _FakeMediaResponse:
    def __init__(
        self,
        *,
        status_code: int = 200,
        json_body: dict[str, Any] | None = None,
        content: bytes = b"",
        content_type: str = "application/octet-stream",
    ):
        self.status_code = status_code
        self._json_body = json_body
        self.content = content
        self.headers = {"content-type": content_type}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            request = httpx.Request("GET", "http://test")
            response = httpx.Response(self.status_code, request=request)
            raise httpx.HTTPStatusError(
                f"HTTP {self.status_code}", request=request, response=response
            )

    def json(self) -> dict[str, Any]:
        return self._json_body or {}


class _FakeSharedHttp:
    def __init__(self, gets: list[Any]):
        self._gets = gets
        self.urls: list[str] = []
        self.options: list[dict[str, Any]] = []

    async def get(self, url: str, **kwargs: Any) -> Any:
        self.urls.append(url)
        self.options.append(kwargs)
        item = self._gets.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


async def test_download_media_via_tmp_url_returns_file_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """tmp_url 换签名直链成功：两次 GET，返回字节与内容类型。"""
    signed = (
        "https://internal-api-drive-stream.feishu.cn/space/api/box/stream/download/x"
    )
    shared = _FakeSharedHttp(
        [
            _FakeMediaResponse(
                json_body={
                    "code": 0,
                    "data": {
                        "tmp_download_urls": [
                            {"file_token": "tok1", "tmp_download_url": signed}
                        ]
                    },
                }
            ),
            _FakeMediaResponse(content=b"jpeg-bytes", content_type="image/jpeg"),
        ]
    )
    monkeypatch.setattr(feishu_client_module, "_shared_http", lambda: shared)
    monkeypatch.setattr(feishu_client_module, "redis_client", SimpleNamespace())
    client = BitableSyncClient(app_id="app", app_secret="secret", app_token="base-x")
    client.get_tenant_access_token = AsyncMock(return_value="token")

    result = await client.download_media_via_tmp_url(
        "https://open.feishu.cn/open-apis/drive/v1/medias/batch_get_tmp_download_url"
        "?file_tokens=tok1&extra=%7B%7D"
    )

    assert result == (b"jpeg-bytes", "image/jpeg", None)
    assert len(shared.urls) == 2
    assert shared.urls[0].startswith("/drive/v1/medias/batch_get_tmp_download_url")
    assert shared.urls[1] == signed
    assert shared.options[0]["follow_redirects"] is False
    assert "headers" not in shared.options[1]


async def test_download_media_via_tmp_url_missing_signed_link(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shared = _FakeSharedHttp([_FakeMediaResponse(json_body={"code": 0, "data": {}})])
    monkeypatch.setattr(feishu_client_module, "_shared_http", lambda: shared)
    monkeypatch.setattr(feishu_client_module, "redis_client", SimpleNamespace())
    client = BitableSyncClient(app_id="app", app_secret="secret", app_token="base-x")
    client.get_tenant_access_token = AsyncMock(return_value="token")

    try:
        await client.download_media_via_tmp_url(
            "https://open.feishu.cn/open-apis/drive/v1/medias/batch_get_tmp_download_url"
            "?file_tokens=tok1"
        )
    except ValueError as exc:
        assert "临时直链" in str(exc)
    else:
        raise AssertionError("expected ValueError when Feishu returns no signed link")


async def test_download_media_via_tmp_url_rejects_non_feishu_url() -> None:
    client = BitableSyncClient(app_id="app", app_secret="secret", app_token="base-x")
    try:
        await client.download_media_via_tmp_url("https://evil.example.com/download")
    except ValueError as exc:
        assert "飞书开放平台" in str(exc)
    else:
        raise AssertionError("expected ValueError for non-Feishu tmp_url")
