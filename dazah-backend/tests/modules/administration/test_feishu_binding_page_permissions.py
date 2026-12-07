from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.router import api_router
from app.core.database import get_db
from app.modules.administration import feishu_read_api
from app.platform.identity import deps
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.schemas import EffectivePageGrantOut, PageDataScopeInput


@pytest.mark.asyncio
async def test_replace_mirror_binding_checks_exact_settings_action(monkeypatch):
    grant = EffectivePageGrantOut(
        page_key="admin:feishu-settings",
        module_code="administration",
        permissions=["access", "query", "operate"],
        data_scope=PageDataScopeInput(scope_type="all"),
        source="role",
    )
    monkeypatch.setattr(
        PagePermissionService, "effective_grants", AsyncMock(return_value=[grant])
    )
    replace = AsyncMock(return_value={"bindings": []})
    monkeypatch.setattr(
        feishu_read_api,
        "build_read_mirror_service",
        AsyncMock(return_value=SimpleNamespace(replace_bindings=replace)),
    )
    app = FastAPI()
    app.include_router(api_router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: None
    actor = SimpleNamespace(role="user")
    app.dependency_overrides[deps.get_current_user] = lambda: actor
    app.dependency_overrides[deps.get_settings] = lambda: SimpleNamespace(
        effective_module_access_mode="roles"
    )
    url = (
        "/api/v1/administration/feishu-read/page-bindings/admin%3Atobacco-gift%3Aitems"
    )
    headers = {"X-Dazah-Page-Key": grant.page_key}
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.put(url, headers=headers, json={"bindings": []})
        assert response.status_code == 403
        replace.assert_not_awaited()

        grant.sensitive_actions = ["sync_config"]
        response = await client.put(url, headers=headers, json={"bindings": []})
        assert response.status_code == 200
        assert response.json()["data"] == {"bindings": []}
        replace.assert_awaited_once_with("admin:tobacco-gift:items", [])
