"""HTTP client for the pollution-source monitoring platform.

Credentials are supplied by the caller. This module does not read environment
files or log tokens, passwords, or upstream response bodies.
"""

from __future__ import annotations

from typing import Any

import httpx

from app.core.exceptions import AppException

LOGIN_TIMEOUT = httpx.Timeout(15.0)
QUERY_TIMEOUT = httpx.Timeout(30.0)


class MonitoringClient:
    def __init__(
        self,
        *,
        base_url: str,
        login_name: str,
        password_md5: str,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._login_name = login_name
        self._password_md5 = password_md5
        self._transport = transport

    def _client(self, timeout: httpx.Timeout) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self._base_url,
            timeout=timeout,
            transport=self._transport,
        )

    async def login(self) -> str:
        if not self._base_url or not self._login_name or not self._password_md5:
            raise AppException(
                status_code=503,
                message="污染源监控尚未配置",
            )
        try:
            async with self._client(LOGIN_TIMEOUT) as client:
                response = await client.post(
                    "/api/auth/getToken",
                    json={"loginName": self._login_name, "pwd": self._password_md5},
                )
        except httpx.TimeoutException as exc:
            raise AppException(status_code=504, message="污染源监控平台超时") from exc
        except httpx.HTTPError as exc:
            raise AppException(
                status_code=502, message="污染源监控平台连接失败"
            ) from exc
        payload = _json_object(response)
        token = (
            (payload.get("data") or {}) if isinstance(payload.get("data"), dict) else {}
        ).get("access_token")
        if response.status_code != 200 or not isinstance(token, str) or not token:
            raise AppException(status_code=502, message="污染源监控平台登录失败")
        return token

    async def list_stations(self, token: str) -> list[dict[str, Any]]:
        payload = await self._post("station/queryStationList", {}, token)
        data = payload.get("data")
        rows = data.get("rows") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            raise AppException(
                status_code=502, message="污染源监控平台返回的站点数据无效"
            )
        return [row for row in rows if isinstance(row, dict)]

    async def history_page(
        self,
        token: str,
        *,
        mn: str,
        data_type: int,
        page: int,
        size: int,
        begin: str,
        end: str,
    ) -> tuple[list[dict[str, Any]], bool]:
        payload = await self._post(
            "stationData/queryHistoryData",
            {
                "mn": mn,
                "type": data_type,
                "page": page,
                "size": size,
                "beginTime": begin,
                "endTime": end,
            },
            token,
        )
        data = payload.get("data")
        if isinstance(data, dict) and isinstance(data.get("data"), dict):
            data = data["data"]
        if not isinstance(data, dict):
            raise AppException(
                status_code=502, message="污染源监控平台返回的监测数据无效"
            )
        rows = data.get("dataList") or []
        if not isinstance(rows, list):
            raise AppException(
                status_code=502, message="污染源监控平台返回的监测数据无效"
            )
        return [row for row in rows if isinstance(row, dict)], bool(
            data.get("isOnline")
        )

    async def _post(
        self, path: str, body: dict[str, Any], token: str
    ) -> dict[str, Any]:
        try:
            async with self._client(QUERY_TIMEOUT) as client:
                response = await client.post(
                    f"/api/{path}",
                    json=body,
                    headers={"Authorization": f"Bearer {token}"},
                )
        except httpx.TimeoutException as exc:
            raise AppException(status_code=504, message="污染源监控平台超时") from exc
        except httpx.HTTPError as exc:
            raise AppException(
                status_code=502, message="污染源监控平台连接失败"
            ) from exc
        if response.status_code != 200:
            raise AppException(status_code=502, message="污染源监控平台返回失败")
        return _json_object(response)


def _json_object(response: httpx.Response) -> dict[str, Any]:
    try:
        payload = response.json()
    except ValueError as exc:
        raise AppException(
            status_code=502, message="污染源监控平台返回的数据无效"
        ) from exc
    if not isinstance(payload, dict):
        raise AppException(status_code=502, message="污染源监控平台返回的数据无效")
    return payload
