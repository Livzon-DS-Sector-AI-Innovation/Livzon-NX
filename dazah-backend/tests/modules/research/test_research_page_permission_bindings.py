from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.router import api_router
from app.core.database import get_db
from app.modules.research.api import service
from app.platform.identity import deps
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.schemas import EffectivePageGrantOut, PageDataScopeInput


@pytest.mark.asyncio
async def test_research_api_uses_exact_page_and_high_risk_permission(monkeypatch):
    grant = EffectivePageGrantOut(
        page_key="rd:projects",
        module_code="research",
        permissions=["access", "query"],
        data_scope=PageDataScopeInput(scope_type="not_applicable"),
        source="role",
    )
    db = SimpleNamespace(execute=AsyncMock())
    monkeypatch.setattr(
        PagePermissionService, "effective_grants", AsyncMock(return_value=[grant])
    )
    list_projects = AsyncMock(return_value=([], 0))
    monkeypatch.setattr(service, "get_projects", list_projects)
    actor = SimpleNamespace(role="user")
    app = FastAPI()
    app.include_router(api_router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[deps.get_current_user] = lambda: actor
    app.dependency_overrides[deps.get_settings] = lambda: SimpleNamespace(
        effective_module_access_mode="roles"
    )

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            "/api/v1/research/projects", headers={"X-Dazah-Page-Key": "rd:projects"}
        )
        assert response.status_code == 200
        assert response.json()["data"] == []
        list_projects.assert_awaited_once()
        response = await client.get(
            "/api/v1/research/projects",
            headers={"X-Dazah-Page-Key": "rd:route-development"},
        )
        assert response.status_code == 403

        grant.page_key = "rd:process-optimization"
        response = await client.get(
            "/api/v1/research/routes",
            headers={"X-Dazah-Page-Key": "rd:process-optimization"},
            params={"status": "planning"},
        )
        assert response.status_code == 403
        db.execute.assert_not_awaited()

        grant.page_key = "rd:pilot-workflow"
        grant.permissions = ["access", "query", "operate"]
        headers = {"X-Dazah-Page-Key": grant.page_key}
        approve = "/api/v1/research/pilot/workflow/not-a-uuid/approve"
        response = await client.post(approve, headers=headers)
        assert response.status_code == 403
        assert "高风险" in response.json()["detail"]
        grant.sensitive_actions = ["approve"]
        response = await client.post(approve, headers=headers)
        assert response.status_code == 404
        assert response.json()["detail"] == "工作流不存在"
