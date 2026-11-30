from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.modules.agent.page_context import resolve_page_context
from app.modules.agent.tool_registration import ensure_agent_tools_registered
from app.modules.agent.tools import tool_registry
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.page_policy import PAGE_DEFINITIONS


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






def test_analytics_descriptor_contains_executable_json_schema():
    ensure_agent_tools_registered()
    spec = tool_registry.require("analytics.aggregate")
    assert spec.result_kind == "statistics"
    assert spec.input_schema["type"] == "object"
    assert "metrics" in spec.input_schema["properties"]
    assert spec.input_schema["examples"]
