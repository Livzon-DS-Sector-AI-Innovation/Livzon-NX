"""Production link handling without external calls."""

from dataclasses import replace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.exceptions import AppException
from app.modules.production import (
    fa450_feishu as wb,
)
from app.modules.production import (
    feishu_links as links,
)
from app.modules.production import (
    fermentation_board_api as board,
)
from app.modules.production.api import router
from app.modules.production.mv_workbook import MV_WORKBOOK
from tests.modules.production.test_page_permission_acceptance import acceptance_app


@pytest.mark.parametrize(
    "url",
    [
        "http://xx.feishu.cn/base/abc",
        "https://xx.feishu.cn.other/base/abc",
        "https://x@xx.feishu.cn/wiki/abc",
        "https://xx.feishu.cn/docs/abc",
        "https://xx.feishu.cn/base/abc?table=../../secret",
    ],
)
def test_reject_invalid_link(url: str) -> None:
    with pytest.raises(ValueError):
        links.parse_link(url)


async def test_wiki_resolves_real_type_and_checks_selected_table() -> None:
    client = AsyncMock()
    client.request.side_effect = [
        {"node": {"obj_type": "bitable", "obj_token": "actual"}},
        {
            "items": [
                {"table_id": "tbl1", "name": "一"},
                {"table_id": "tbl2", "name": "二"},
            ]
        },
        {"items": [{"field_name": "批号"}]},
        {"items": []},
    ]
    result = await links.check_source(
        client, "https://xx.feishu.cn/wiki/node?table=tbl2&view=v", "base"
    )
    assert result.token == "actual" and result.child == "tbl2"
    assert "/actual/tables/tbl2/records" in client.request.call_args.args[1]


async def test_sheet_without_tab_and_no_wrong_fallback() -> None:
    client = AsyncMock()
    client.request.side_effect = [
        {"sheets": [{"sheet_id": "s", "title": "一"}]},
        {"valueRange": {"values": []}},
    ]
    result = await links.check_source(
        client, "https://x.feishu.cn/sheets/doc", "sheets"
    )
    assert result.child == "s"
    client.request.side_effect = [{"sheets": [{"sheet_id": "s"}, {"sheet_id": "t"}]}]
    with pytest.raises(AppException, match="多个"):
        await links.check_source(client, "https://x.feishu.cn/sheets/doc", "sheets")
    with pytest.raises(AppException, match="电子表格"):
        await links.check_source(client, "https://x.feishu.cn/base/doc", "sheets")
    client.request.side_effect = [{"node": {"obj_type": "docx", "obj_token": "no"}}]
    with pytest.raises(AppException, match="普通文档"):
        await links.check_source(client, "https://x.feishu.cn/wiki/doc", "base")


async def test_permission_error_is_specific_and_redacted() -> None:
    client = AsyncMock()
    response = httpx.Response(
        400,
        json={
            "code": 99991672,
            "error": {"permission_violations": [{"subject": "bitable:app:readonly"}]},
            "msg": "private",
        },
    )
    client.request.side_effect = httpx.HTTPStatusError(
        "private",
        response=response,
        request=httpx.Request("GET", "https://example.test/private"),
    )
    with pytest.raises(AppException) as exc:
        await links.check_source(client, "https://x.feishu.cn/base/abc", "base")
    assert (
        "bitable:app:readonly" in exc.value.message
        and "private" not in exc.value.message
    )
    client.request.side_effect = httpx.ConnectError("private")
    with pytest.raises(AppException, match="网络"):
        await links.check_source(client, "https://x.feishu.cn/base/abc", "base")


async def test_base_sync_is_atomic_and_paginates(
    monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession
) -> None:
    monkeypatch.setattr(
        board, "MV_WORKBOOK", replace(MV_WORKBOOK, setting_key="mv_test_" + uuid4().hex)
    )
    monkeypatch.setattr(wb, "encrypt_secret", lambda _: "masked")
    monkeypatch.setattr(wb, "decrypt_secret", lambda _: "fixture")
    failed = False

    async def request(client, method, path, **kwargs):
        assert method == "GET"
        if path.endswith("get_node"):
            return {"node": {"obj_type": "bitable", "obj_token": "baseActual"}}
        if path.endswith("/tables"):
            return {"items": [{"name": "基础数据", "table_id": "tbl1"}]}
        if path.endswith("/fields"):
            return {"items": [{"field_name": "批号"}, {"field_name": "备注"}]}
        assert path.endswith("/tbl1/records")
        if failed:
            raise httpx.ReadTimeout("private")
        if kwargs["params"].get("page_token"):
            return {
                "items": [
                    {"record_id": "rec2", "fields": {"批号": "26090", "备注": "第二页"}}
                ]
            }
        return {
            "items": [{"record_id": "rec1", "fields": {"批号": 26089, "备注": 0}}],
            "has_more": True,
            "page_token": "next",
        }

    monkeypatch.setattr(wb.FeishuClient, "request", request)
    app, _ = acceptance_app(
        router,
        monkeypatch,
        "production:overview",
        actions=("sync_config",),
        scope_type="production_fermentation",
        visible_sections=["MV"],
    )
    path = "/api/v1/production/mv/fermentation/source"
    async with AsyncSession(
        bind=await db_session.connection(), join_transaction_mode="create_savepoint"
    ) as db:
        app.dependency_overrides[get_db] = lambda: db
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"X-Dazah-Page-Key": "production:overview"},
        ) as c:
            body = {
                "url": "https://x.feishu.cn/wiki/node?table=tbl1",
                "app_id": "cli_test",
                "app_secret": "stub",
            }
            response = await c.post(path + "/sync", json=body)
            assert response.status_code == 200
            data = response.json()["data"]
            assert [row["batch"] for row in data["rows"]] == ["MV-26089", "MV-26090"]
            assert data["rows"][0]["values"]["BF"] == "0"
            assert data["sheets"][0]["url"].endswith("/base/baseActual?table=tbl1")
            failed = True
            rejected = await c.post(
                path + "/sync",
                json={"url": "https://x.feishu.cn/base/another", "app_id": "cli_test"},
            )
            assert rejected.status_code == 504
            assert "private" not in rejected.text
            current = (await c.get(path)).json()["data"]
            assert (
                current["url"] == data["url"] and current["version"] == data["version"]
            )
