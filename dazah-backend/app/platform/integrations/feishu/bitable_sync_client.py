"""Feishu Bitable sync transport with explicit credentials and shared app limits."""

import asyncio
import hashlib
import random
import time
from collections.abc import Awaitable
from typing import Any, cast
from urllib.parse import quote

import httpx

from app.core.redis import redis_client
from app.platform.integrations.feishu.auth import FeishuCredentialsRequiredError
from app.platform.integrations.feishu.utils import OPEN_API_BASE_URL

TOKEN_TTL_SECONDS = 90 * 60
_TENANT_AUTH_ERROR_CODES = {99991661, 99991663, 99991665}
_MEDIA_EXCHANGE_PATH = "/drive/v1/medias/batch_get_tmp_download_url"

_shared_http_client: httpx.AsyncClient | None = None


def _shared_http() -> httpx.AsyncClient:
    """进程级共享连接池：避免每次请求重建 TCP+TLS 连接。

    编辑保存/详情打开/增量同步都走这里，单次请求省去 100-500ms 的
    连接建立开销；超时按调用点以 per-request timeout 传入。
    """
    global _shared_http_client
    if _shared_http_client is None or getattr(_shared_http_client, "is_closed", False):
        import os

        proxy = os.getenv("FEISHU_HTTPS_PROXY", "").strip()
        if proxy:
            _shared_http_client = httpx.AsyncClient(
                base_url=OPEN_API_BASE_URL, proxy=proxy
            )
        else:
            _shared_http_client = httpx.AsyncClient(base_url=OPEN_API_BASE_URL)
    return _shared_http_client


def _token_cache_key(app_id: str, app_secret: str) -> str:
    # Keep existing Redis keys shared by mixed versions during a rolling deployment.
    digest = hashlib.sha256(f"{app_id}\0{app_secret}".encode()).hexdigest()[:24]
    return f"warehouse:feishu:tenant_token:{digest}"


class FeishuBitableError(RuntimeError):
    """Expose a numeric business code separately from provider diagnostics."""

    def __init__(self, message: str, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


class BitableSyncClient:
    _rate_locks: dict[str, asyncio.Lock] = {}
    _last_request_at: dict[str, float] = {}

    def __init__(
        self,
        *,
        app_id: str,
        app_secret: str,
        app_token: str,
        retry_transient: bool = True,
        request_timeout: float = 15.0,
    ) -> None:
        self.app_id = app_id
        self.app_secret = app_secret
        self.app_token = app_token
        self._retry_transient = retry_transient
        self._request_timeout = request_timeout

    async def _wait_for_shared_rate_slot(self) -> None:
        if not hasattr(redis_client, "eval"):
            return
        key = "warehouse:feishu:qps:" + hashlib.sha256(self.app_id.encode()).hexdigest()
        member = f"{time.time_ns()}-{random.random()}"
        while True:
            wait_ms = await cast(
                Awaitable[Any],
                redis_client.eval(
                    "local t=redis.call('time'); "
                    "local now=t[1]*1000+math.floor(t[2]/1000); "
                    "redis.call('zremrangebyscore',KEYS[1],0,now-1000); "
                    "if redis.call('zcard',KEYS[1]) < tonumber(ARGV[2]) then "
                    "redis.call('zadd',KEYS[1],now,ARGV[1]); "
                    "redis.call('expire',KEYS[1],2); "
                    "return 0 end; "
                    "local first=redis.call('zrange',KEYS[1],0,0,'WITHSCORES'); "
                    "return math.max(1,1000-(now-tonumber(first[2])))",
                    1,
                    key,
                    member,
                    5,
                ),
            )
            if int(wait_ms or 0) <= 0:
                return
            await asyncio.sleep(int(wait_ms) / 1000 + random.uniform(0.005, 0.025))

    async def get_tenant_access_token(self, *, force_refresh: bool = False) -> str:
        if not self.app_id or not self.app_secret:
            raise FeishuCredentialsRequiredError()

        cache_key = _token_cache_key(self.app_id, self.app_secret)
        if not force_refresh:
            cached = await redis_client.get(cache_key)
            if cached:
                return str(cached)

        resp = await _shared_http().post(
            f"{OPEN_API_BASE_URL}/auth/v3/tenant_access_token/internal",
            json={"app_id": self.app_id, "app_secret": self.app_secret},
            timeout=10.0,
        )
        resp.raise_for_status()
        try:
            body = resp.json()
        except ValueError:
            raise FeishuBitableError("飞书认证响应格式异常") from None
        if not isinstance(body, dict):
            raise FeishuBitableError("飞书认证响应格式异常")
        code = body.get("code")
        if type(code) is not int or code != 0:
            code = code if type(code) is int else None
            raise FeishuBitableError(
                f"飞书认证失败（code={code}）" if code is not None else "飞书认证失败",
                code,
            )

        token = body.get("tenant_access_token")
        if not isinstance(token, str) or not token:
            raise FeishuBitableError("tenant_access_token 响应为空")

        expire = body.get("expire")
        ttl = TOKEN_TTL_SECONDS
        if type(expire) is int:
            if expire <= 0:
                raise FeishuBitableError("飞书返回的凭证有效期无效")
            ttl = min(ttl, max(1, expire - 60))
        await redis_client.set(cache_key, token, ex=ttl)
        return token

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        force_token_refresh: bool = False,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        lock = self._rate_locks.setdefault(self.app_id, asyncio.Lock())
        max_attempts = 6 if self._retry_transient else 2
        refresh_token = force_token_refresh
        auth_retry_available = not force_token_refresh

        for attempt in range(max_attempts):
            can_retry = attempt + 1 < max_attempts
            async with lock:
                wait_for = 0.2 - (
                    time.monotonic() - self._last_request_at.get(self.app_id, 0)
                )
                if wait_for > 0:
                    await asyncio.sleep(wait_for)
                await self._wait_for_shared_rate_slot()
                token = await self.get_tenant_access_token(force_refresh=refresh_token)
                refresh_token = False

                try:
                    resp = await _shared_http().request(
                        method,
                        path,
                        params=params,
                        json=json_body,
                        headers={
                            "Authorization": f"Bearer {token}",
                            "Content-Type": "application/json; charset=utf-8",
                        },
                        timeout=timeout
                        if timeout is not None
                        else self._request_timeout,
                    )
                except (httpx.TimeoutException, httpx.NetworkError):
                    if not self._retry_transient or not can_retry:
                        raise
                    delay = min(2**attempt, 16)
                else:
                    self._last_request_at[self.app_id] = time.monotonic()
                    try:
                        parsed = resp.json()
                    except ValueError:
                        parsed = None
                    body = parsed if isinstance(parsed, dict) else {}
                    raw_code = body.get("code")
                    code = raw_code if type(raw_code) is int else None
                    message = str(body.get("msg") or "")
                    auth_failed = (
                        resp.status_code == 401 or code in _TENANT_AUTH_ERROR_CODES
                    )
                    if auth_failed and auth_retry_available and can_retry:
                        auth_retry_available = False
                        refresh_token = True
                        continue
                    retryable = (
                        resp.status_code == 429
                        or resp.status_code >= 500
                        or code in {1254290, 1254045}
                        or "data not ready" in message.lower()
                    )
                    if (
                        self._retry_transient
                        and can_retry
                        and not auth_failed
                        and retryable
                    ):
                        retry_after = resp.headers.get("Retry-After")
                        try:
                            delay = (
                                float(retry_after)
                                if retry_after
                                else min(2**attempt, 16)
                            )
                        except ValueError:
                            delay = min(2**attempt, 16)
                    else:
                        if code is not None and code != 0:
                            for value in (self.app_secret, token, self.app_token):
                                if value:
                                    message = message.replace(value, "***")
                            raise FeishuBitableError(
                                (message or f"飞书请求失败（code={code}）")[:300], code
                            )
                        resp.raise_for_status()
                        if code != 0:
                            raise FeishuBitableError("飞书响应格式异常")
                        data = body.get("data")
                        return data if isinstance(data, dict) else {}

                await asyncio.sleep(delay + random.uniform(0, 0.3))
        raise FeishuBitableError("飞书请求重试次数已耗尽")

    async def list_tables(self, *, page_size: int = 100) -> list[dict[str, Any]]:
        return await self._list_metadata(
            f"/bitable/v1/apps/{self.app_token}/tables", page_size
        )

    async def list_fields(
        self,
        table_id: str,
        *,
        page_size: int = 100,
    ) -> list[dict[str, Any]]:
        return await self._list_metadata(
            f"/bitable/v1/apps/{self.app_token}/tables/{table_id}/fields", page_size
        )

    async def _list_metadata(self, path: str, page_size: int) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        params: dict[str, Any] = {"page_size": page_size}
        seen_cursors: set[str] = set()
        while True:
            data = await self.request("GET", path, params=params)
            entries.extend(
                item for item in (data.get("items") or []) if isinstance(item, dict)
            )
            cursor = data.get("page_token")
            if not data.get("has_more"):
                return entries
            if not isinstance(cursor, str) or not cursor or cursor in seen_cursors:
                raise FeishuBitableError("飞书元数据分页游标无效")
            seen_cursors.add(cursor)
            params["page_token"] = cursor

    async def search_records(
        self,
        table_id: str,
        *,
        page_size: int = 100,
        page_token: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"page_size": page_size}
        if page_token:
            params["page_token"] = page_token
        data = await self.request(
            "POST",
            f"/bitable/v1/apps/{self.app_token}/tables/{table_id}/records/search",
            params=params,
            json_body={},
            timeout=30.0,
        )
        items = data.get("items")
        if items is None:
            items = []
        if not isinstance(items, list) or any(
            not isinstance(item, dict) for item in items
        ):
            raise FeishuBitableError("飞书记录列表格式无效")
        has_more = data.get("has_more", False)
        if not isinstance(has_more, bool):
            raise FeishuBitableError("飞书记录分页状态无效")
        return {
            "items": items,
            "has_more": has_more,
            "page_token": data.get("page_token"),
            "total": data.get("total"),
        }

    async def download_media(self, file_token: str) -> tuple[bytes, str, str | None]:
        await self._wait_for_shared_rate_slot()
        token = await self.get_tenant_access_token()
        response = await _shared_http().get(
            f"/drive/v1/medias/{quote(file_token, safe='')}/download",
            headers={"Authorization": f"Bearer {token}"},
            timeout=30.0,
            follow_redirects=True,
        )
        response.raise_for_status()
        return (
            response.content,
            response.headers.get("content-type", "application/octet-stream"),
            response.headers.get("content-disposition"),
        )

    async def download_media_via_tmp_url(
        self, tmp_url: str
    ) -> tuple[bytes, str, str | None]:
        """Base 附件回退通道：记录自带 tmp_url（batch_get_tmp_download_url 查询串）
        换签名直链后取流。

        应用未开通云盘下载权限时 medias/download 会返回无响应体的 400；
        本通道权限判定走 bitable（与读记录一致），无需额外云盘 scope。
        """
        prefix = f"{OPEN_API_BASE_URL}{_MEDIA_EXCHANGE_PATH}?"
        if not tmp_url.startswith(prefix):
            raise ValueError("tmp_url 不是飞书开放平台地址")
        await self._wait_for_shared_rate_slot()
        token = await self.get_tenant_access_token()
        response = await _shared_http().get(
            tmp_url.removeprefix(OPEN_API_BASE_URL),
            headers={"Authorization": f"Bearer {token}"},
            timeout=30.0,
            follow_redirects=False,
        )
        response.raise_for_status()
        entries = (response.json().get("data") or {}).get("tmp_download_urls") or []
        signed_url = next(
            (
                item.get("tmp_download_url")
                for item in entries
                if isinstance(item, dict)
                and isinstance(item.get("tmp_download_url"), str)
            ),
            None,
        )
        if not signed_url:
            raise ValueError("飞书未返回附件临时直链")
        signed_target = httpx.URL(signed_url)
        if signed_target.scheme != "https" or not signed_target.host:
            raise ValueError("飞书附件临时直链不是 HTTPS 地址")
        file_response = await _shared_http().get(
            signed_url,
            timeout=60.0,
            follow_redirects=True,
        )
        file_response.raise_for_status()
        return (
            file_response.content,
            file_response.headers.get("content-type", "application/octet-stream"),
            file_response.headers.get("content-disposition"),
        )

    async def subscribe_bitable(self) -> bool:
        await self.request(
            "POST",
            f"/drive/v1/files/{self.app_token}/subscribe",
            params={"file_type": "bitable"},
        )
        return True

    async def get_wiki_node(self, node_token: str) -> dict[str, Any]:
        data = await self.request(
            "GET", "/wiki/v2/spaces/get_node", params={"token": node_token}
        )
        node = data.get("node")
        if not isinstance(node, dict):
            raise RuntimeError("飞书未返回 Wiki 节点")
        return node

    async def list_wiki_children(
        self, *, space_id: str, parent_node_token: str
    ) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        page_token: str | None = None
        while True:
            params: dict[str, Any] = {
                "parent_node_token": parent_node_token,
                "page_size": 50,
            }
            if page_token:
                params["page_token"] = page_token
            data = await self.request(
                "GET", f"/wiki/v2/spaces/{space_id}/nodes", params=params
            )
            items.extend(
                item for item in data.get("items", []) if isinstance(item, dict)
            )
            if not data.get("has_more"):
                break
            page_token = str(data.get("page_token") or "")
            if not page_token:
                break
        return items

    async def discover_wiki_bases(self, root_token: str) -> list[dict[str, Any]]:
        root = await self.get_wiki_node(root_token)
        space_id = str(root.get("space_id") or "")
        if not space_id:
            raise RuntimeError("Wiki 根节点缺少 space_id")
        root_title = str(root.get("title") or root_token)
        queue: list[tuple[dict[str, Any], list[dict[str, str]]]] = [
            (root, [{"token": root_token, "title": root_title}])
        ]
        visited: set[str] = set()
        bases: list[dict[str, Any]] = []
        while queue:
            node, path = queue.pop(0)
            node_token = str(node.get("node_token") or root_token)
            if node_token in visited:
                continue
            visited.add(node_token)
            if len(visited) > 10000:
                raise RuntimeError("Wiki 节点超过安全上限 10000")
            if str(node.get("obj_type") or "") == "bitable":
                app_token = str(node.get("obj_token") or "")
                if app_token:
                    bases.append({"app_token": app_token, "path": path})
            if not node.get("has_child"):
                continue
            children = await self.list_wiki_children(
                space_id=space_id, parent_node_token=node_token
            )
            for child in children:
                child_token = str(child.get("node_token") or "")
                title = str(child.get("title") or child_token)
                queue.append((child, [*path, {"token": child_token, "title": title}]))
        return bases
