from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.modules.agent.page_context import read_browser_snapshot, resolve_page_context
from app.modules.agent.tool_registration import ensure_agent_tools_registered
from app.modules.agent.tools import tool_registry
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.page_policy import PAGE_DEFINITIONS, page_key_for_route


@pytest.mark.asyncio
async def test_page_hints_are_resolved_from_live_grants_not_client_authority(
    monkeypatch,
):
    page = next(p for p in PAGE_DEFINITIONS if p.module_code == "production")
    grants = AsyncMock(
        return_value=[SimpleNamespace(page_key=page.page_key, permissions=["query"])]
    )
    monkeypatch.setattr(PagePermissionService, "effective_grants", grants)
    hint = {
        "route_path": page.route_path,
        "page_key": "spoof",
        "user_id": "spoof",
        "filters": {"status": "open", "token": "private", "keyword": "x" * 201},
    }
    result = await resolve_page_context(object(), user=object(), hint=hint)
    assert result.page_key == page.page_key and result.page_name == page.page_name
    assert result.filters == {"status": "open"}
    grants.return_value = []
    assert await resolve_page_context(object(), user=object(), hint=hint) is None
    grants.side_effect = HTTPException(403, "scope unavailable")
    with pytest.raises(HTTPException):
        await resolve_page_context(object(), user=object(), hint=hint)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "hint",
    [
        None,
        "text",
        {},
        {"route_path": "https://untrusted/page"},
        {"route_path": "/settings"},
        {"route_path": "/purchasing/supplier/unregistered/path"},
        {"route_path": "/purchasing/supplier/%2E%2E"},
        {"route_path": "/x" * 301},
    ],
)
async def test_unknown_or_management_routes_do_not_become_business_context(
    monkeypatch, hint
):
    grants = AsyncMock()
    monkeypatch.setattr(PagePermissionService, "effective_grants", grants)
    assert await resolve_page_context(object(), user=object(), hint=hint) is None
    grants.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("route", [
    "/production/batches", "/quality/deviations/12345678-1234-1234-1234-123456789abc",
])
async def test_reviewed_routes_keep_current_path_and_use_server_grants(
    monkeypatch, route,
):
    page_key = page_key_for_route(route)
    assert page_key is not None
    grants = AsyncMock(return_value=[
        SimpleNamespace(page_key=page_key, permissions=["access", "query"]),
    ])
    monkeypatch.setattr(PagePermissionService, "effective_grants", grants)
    result = await resolve_page_context(
        object(), user=object(), hint={"route_path": route},
    )
    assert result is not None
    assert result.route_path == route
    assert result.page_key == page_key


def test_snapshot_is_bounded_and_discards_credential_fields():
    snapshot = {
        "text": "批号 | 状态\nB-01 | 待审核\nAPI Key | synthetic\nBearer synthetic",
        "actions": [
            {"label": "导出", "disabled": True, "selected": False},
            {"label": "查看密码", "disabled": False, "selected": False},
        ],
        "truncated": False,
    }
    hint = {"route_path": "/production/batches", "snapshot": snapshot}
    result = read_browser_snapshot(hint)
    assert result is not None
    assert result.text == "批号 | 状态\nB-01 | 待审核"
    assert [item.label for item in result.actions] == ["导出"]
    assert read_browser_snapshot({**hint, "route_path": "/hr/settings/feishu"}) is None
    assert read_browser_snapshot({
        **hint, "snapshot": {**snapshot, "text": "x" * 3601},
    }) is None
    assert read_browser_snapshot({
        **hint, "snapshot": {**snapshot, "actions": snapshot["actions"] * 13},
    }) is None
    assert read_browser_snapshot({
        **hint, "snapshot": {**snapshot, "truncated": "true"},
    }) is None


def test_only_bounded_visible_chart_data_is_available_for_page_analysis():
    chart = {"title": "用电量", "data": "周一=0\n密码=synthetic", "truncated": False}
    snapshot = {"text": "", "charts": [chart], "truncated": False}
    hint = {"route_path": "/energy/reports", "snapshot": snapshot}
    result = read_browser_snapshot(hint)
    assert result is not None and result.charts is not None
    assert result.charts[0].data == "周一=0"
    assert read_browser_snapshot({
        **hint, "snapshot": {**snapshot, "charts": [chart] * 9},
    }) is None
    assert read_browser_snapshot({
        **hint, "snapshot": {**snapshot, "charts": [{**chart, "data": "x" * 1801}]},
    }) is None


def test_analytics_descriptor_contains_executable_json_schema():
    ensure_agent_tools_registered()
    spec = tool_registry.require("analytics.aggregate")
    assert spec.result_kind == "statistics"
    assert spec.input_schema["type"] == "object"
    assert "metrics" in spec.input_schema["properties"]
    assert spec.input_schema["examples"]
