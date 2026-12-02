"""Bitable 写接口 user_id_type 透传与 union_id 自动识别。

人事应用目录选人后写其他应用（质量）多维表格成员字段必须用 union_id
命名空间；fields_need_union_user_id 负责按字段值判定，create/update 负责
透传 query 参数。
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest

from app.platform.integrations.feishu.bitable import (
    BitableClient,
    fields_need_union_user_id,
)


class _FakeFeishuClient:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        self.calls.append({"method": method, "path": path, **kwargs})
        return {"record": {"record_id": "rec-1"}}


def _client() -> tuple[BitableClient, _FakeFeishuClient]:
    fake = _FakeFeishuClient()
    client = BitableClient.__new__(BitableClient)
    client.app_token = "app-token"
    client.client = fake  # type: ignore[attr-defined]
    return client, fake


def test_fields_need_union_user_id_detects_on_prefix() -> None:
    assert fields_need_union_user_id(
        {"负责人": [{"id": "on_union_1"}]}
    ) is True
    assert fields_need_union_user_id(
        {"负责人": [{"id": "ou_open_1"}]}
    ) is False
    assert fields_need_union_user_id({"标题": "x", "人数": 3}) is False
    assert fields_need_union_user_id(
        {"混合": [{"id": "ou_a"}, {"id": "on_b"}]}
    ) is True


@pytest.mark.anyio
async def test_create_record_passes_user_id_type_param() -> None:
    client, fake = _client()
    await client.create_record("tbl-1", {"a": 1}, user_id_type="union_id")
    call = fake.calls[0]
    assert call["method"] == "POST"
    assert call["params"] == {"user_id_type": "union_id"}
    assert call["json"] == {"fields": {"a": 1}}


@pytest.mark.anyio
async def test_create_record_default_open_id_param() -> None:
    client, fake = _client()
    await client.create_record("tbl-1", {"a": 1})
    assert fake.calls[0]["params"] == {"user_id_type": "open_id"}


@pytest.mark.anyio
async def test_record_version_and_no_retry_options_are_forwarded() -> None:
    client, fake = _client()
    await client.get_record("tbl-1", "rec-1", automatic_fields=True, retry=False)
    await client.update_record("tbl-1", "rec-1", {"progress": "pending"}, retry=False)
    await client.create_record("tbl-1", {"progress": "pending"}, retry=False)
    assert [call["method"] for call in fake.calls] == ["GET", "PUT", "POST"]
    assert fake.calls[0]["params"] == {
        "user_id_type": "open_id",
        "automatic_fields": True,
    }
    assert all(call["retry"] is False for call in fake.calls)


@pytest.mark.anyio
async def test_create_record_passes_idempotency_token_in_query() -> None:
    client, fake = _client()
    token = "b3f0b8f0-331c-4b7d-abb8-2a08a6df3bee"
    await client.create_record("tbl-1", {"a": 1}, retry=False, client_token=token)
    assert fake.calls[0]["params"] == {"user_id_type": "open_id", "client_token": token}
    assert fake.calls[0]["retry"] is False


@pytest.mark.anyio
@pytest.mark.parametrize(("reported", "expected"), [(False, None), (0.5, None), (0, 0)])
async def test_search_page_requires_an_integer_total(
    reported: bool | float | int, expected: int | None
) -> None:
    client, _fake = _client()
    client.client.request = AsyncMock(
        return_value={"items": [], "has_more": False, "total": reported}
    )
    page = await client.search_records_page(
        "tbl-1", filter_str='CurrentValue.[编号] = "A"'
    )
    assert page["total"] == expected


@pytest.mark.anyio
@pytest.mark.parametrize("result", [
    {"has_more": False, "total": 1},
    {"items": [], "has_more": "false", "total": 0},
    {"items": [], "has_more": False, "total": False},
    {"items": ["bad-row"], "has_more": False, "total": 1},
])
async def test_strict_search_page_rejects_invalid_snapshot_metadata(
    result: dict[str, object],
) -> None:
    client, _fake = _client()
    client.client.request = AsyncMock(return_value=result)
    with pytest.raises(RuntimeError, match="Invalid Feishu record page"):
        await client.search_records_page("tbl-1", strict=True)


@pytest.mark.anyio
async def test_strict_search_page_accepts_confirmed_empty_snapshot() -> None:
    client, _fake = _client()
    client.client.request = AsyncMock(return_value={"has_more": False, "total": 0})
    assert await client.search_records_page("tbl-1", strict=True) == {
        "items": [], "has_more": False, "page_token": None, "total": 0,
    }
