"""Feishu HTTP client with auth and retry."""

import asyncio
import logging
from typing import Any

import httpx

from app.platform.integrations.base import IntegrationClient
from app.platform.integrations.feishu.auth import FeishuAuth, open_feishu_client

logger = logging.getLogger(__name__)

# 外部 API 容错策略（后端规范）：最多 3 次重试，指数退避 1s/2s/4s。
# 仅对可判定的瞬时故障重试：连接层错误（请求未送达，重试幂等安全）
# 与 HTTP 429/5xx；ReadTimeout 等"可能已送达"的错误不重试，
# 避免写操作重复。
_MAX_RETRIES = 3
_BACKOFF_SECONDS = (1.0, 2.0, 4.0)
# 飞书 GET /records 等只读接口偶发 400（服务端抖动），纳入重试；POST 写操作不重试 400
_RETRYABLE_STATUS = {429, 500, 502, 503, 504}
_RETRYABLE_EXC = (httpx.ConnectError, httpx.ConnectTimeout)


def _is_retryable(method: str, status_code: int) -> bool:
    if status_code in _RETRYABLE_STATUS:
        return True
    return method == "GET" and status_code == 400


class FeishuApiError(RuntimeError):
    """An explicit Feishu business rejection with a numeric code."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


class FeishuClient(IntegrationClient):
    system_name = "feishu"
    base_url = "https://open.feishu.cn/open-apis"

    def __init__(
        self,
        app_id: str | None = None,
        app_secret: str | None = None,
    ) -> None:
        self.app_id = app_id
        self.app_secret = app_secret

    async def health_check(self) -> dict[str, Any]:
        try:
            await FeishuAuth.get_tenant_access_token(self.app_id, self.app_secret)
            return {"status": "ok"}
        except Exception as e:
            return {"status": "error", "message": str(e)}

    async def request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
        retry: bool = True,
    ) -> dict[str, Any]:
        token = await FeishuAuth.get_tenant_access_token(self.app_id, self.app_secret)
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=utf-8",
        }

        data: dict[str, Any] = {}
        max_retries = _MAX_RETRIES if retry else 0
        for attempt in range(max_retries + 1):
            try:
                async with open_feishu_client(base_url=self.base_url) as client:
                    resp = await client.request(
                        method,
                        path,
                        headers=headers,
                        json=json,
                        params=params,
                        timeout=timeout if timeout is not None else 15.0,
                    )
                if attempt < max_retries and _is_retryable(method, resp.status_code):
                    delay = _BACKOFF_SECONDS[attempt]
                    logger.warning(
                        "Feishu API %s %s returned %s, retry %s/%s in %.0fs",
                        method,
                        path,
                        resp.status_code,
                        attempt + 1,
                        max_retries,
                        delay,
                        extra={"mod": "feishu"},
                    )
                    await asyncio.sleep(delay)
                    continue
                resp.raise_for_status()
                data = resp.json()
            except _RETRYABLE_EXC as exc:
                if attempt >= max_retries:
                    raise
                delay = _BACKOFF_SECONDS[attempt]
                logger.warning(
                    "Feishu API %s %s connection error (%s), retry %s/%s in %.0fs",
                    method,
                    path,
                    exc.__class__.__name__,
                    attempt + 1,
                    max_retries,
                    delay,
                    extra={"mod": "feishu"},
                )
                await asyncio.sleep(delay)
                continue
            break

        if not isinstance(data, dict):
            raise RuntimeError("Feishu API response was not an object")
        code = data.get("code")
        if type(code) is not int:
            raise RuntimeError("Feishu API response did not include a numeric code")
        if code != 0:
            message = f"Feishu API error: code={code}"
            if retry:
                # Older callers inspect the diagnostic text when their API returns
                # a business rejection. The no-retry path keeps only the numeric code.
                message += f", msg={data.get('msg')}, path={path}"
            raise FeishuApiError(code, message)
        payload = data.get("data", {})
        return payload if isinstance(payload, dict) else {}
