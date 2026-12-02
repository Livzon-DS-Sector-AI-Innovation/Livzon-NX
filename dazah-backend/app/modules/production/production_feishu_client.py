"""Production projections over the shared Feishu transport."""

from collections.abc import AsyncIterator, Awaitable
from typing import Any
from urllib.parse import quote

import httpx
from redis.exceptions import RedisError

from app.platform.integrations.feishu.bitable_sync_client import (
    BitableSyncClient,
    FeishuBitableError,
)


async def _call[Result](operation: Awaitable[Result]) -> Result:
    """Keep provider messages and request URLs out of production errors."""
    try:
        return await operation
    except FeishuBitableError as exc:
        if exc.code is not None:
            raise RuntimeError(f"飞书请求失败（code={exc.code}）") from None
        raise RuntimeError("飞书响应格式无效") from None
    except httpx.HTTPStatusError as exc:
        raise RuntimeError(f"飞书请求失败（HTTP {exc.response.status_code}）") from None
    except httpx.RequestError:
        raise RuntimeError("飞书连接失败，请稍后重试") from None
    except RedisError:
        raise RuntimeError("飞书认证或限流服务暂不可用") from None


class ProductionFeishuClient:
    def __init__(self, app_id: str, app_secret: str, app_token: str) -> None:
        self._transport = BitableSyncClient(
            app_id=app_id,
            app_secret=app_secret,
            app_token=app_token,
            retry_transient=False,
            request_timeout=30.0,
        )

    async def check_credentials(self) -> None:
        await _call(self._transport.get_tenant_access_token(force_refresh=True))

    async def list_tables(self, page_size: int = 100) -> list[dict[str, Any]]:
        tables = await _call(self._transport.list_tables(page_size=page_size))
        return [
            {"table_id": item.get("table_id"), "name": item.get("name")}
            for item in tables
        ]

    async def list_records(
        self, table_id: str, page_size: int = 100, page_token: str | None = None
    ) -> dict[str, Any]:
        return await _call(
            self._transport.search_records(
                table_id, page_size=page_size, page_token=page_token
            )
        )

    async def list_fields(self, table_id: str) -> list[dict[str, Any]]:
        return await _call(self._transport.list_fields(table_id))

    async def subscribe(self) -> bool:
        return await _call(self._transport.subscribe_bitable())

    async def get_contact_user(self, open_id: str) -> dict[str, Any]:
        payload = await _call(
            self._transport.request(
                "GET",
                f"/contact/v3/users/{quote(open_id, safe='')}",
                params={"user_id_type": "open_id"},
            )
        )
        user = payload.get("user")
        return user if isinstance(user, dict) else {}

    async def list_contact_users(self) -> list[dict[str, Any]]:
        payload = await _call(
            self._transport.request(
                "GET",
                "/contact/v3/users",
                params={"page_size": 100, "department_id_type": "open_department_id"},
            )
        )
        return [item for item in (payload.get("items") or []) if isinstance(item, dict)]


async def iter_record_pages(
    client: ProductionFeishuClient, table_id: str, *, page_size: int = 100
) -> AsyncIterator[list[dict[str, Any]]]:
    """Read records in source order and reject inconsistent pagination."""
    cursor: str | None = None
    seen_cursors: set[str] = set()
    expected_total: int | None = None
    fetched = 0
    while True:
        page = await client.list_records(
            table_id, page_size=page_size, page_token=cursor
        )
        items = page["items"]
        fetched += len(items)
        reported_total = page.get("total")
        if reported_total is not None:
            if type(reported_total) is not int or reported_total < 0:
                raise RuntimeError("飞书记录总数无效")
            if expected_total is not None and reported_total != expected_total:
                raise RuntimeError("飞书记录总数在分页期间变化，请重试同步")
            expected_total = reported_total

        has_more = page.get("has_more", False)
        if expected_total is not None and (
            fetched > expected_total or (not has_more and fetched != expected_total)
        ):
            raise RuntimeError("飞书分页实际读取数量与记录总数不一致")
        if has_more:
            cursor = page.get("page_token")
            if not isinstance(cursor, str) or not cursor or cursor in seen_cursors:
                raise RuntimeError("飞书记录分页游标无效")
            seen_cursors.add(cursor)

        yield items
        if not has_more:
            return


async def read_record_snapshot(
    client: ProductionFeishuClient, table_id: str, *, page_size: int = 500
) -> dict[str, dict[str, Any]]:
    """Collect a complete snapshot before callers compare or write any rows."""
    records: dict[str, dict[str, Any]] = {}
    async for items in iter_record_pages(client, table_id, page_size=page_size):
        for item in items:
            record_id = item.get("record_id")
            if (
                not isinstance(record_id, str)
                or not record_id.strip()
                or record_id in records
            ):
                raise RuntimeError("飞书记录标识缺失或重复，请重试同步")
            records[record_id] = item
    return records
