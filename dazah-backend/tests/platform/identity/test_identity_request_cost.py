from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient
from starlette.requests import Request

from app.core.database import get_db
from app.platform.identity import api, deps, permission_middleware, rbac
from app.platform.identity.page_permission_repository import PagePermissionRepository
from app.platform.identity.page_permissions import PagePermissionService


@pytest.mark.asyncio
async def test_me_reuses_roles_only_within_the_same_request(monkeypatch):
    user = SimpleNamespace(id=uuid4(), name="test", role="user")
    roles = AsyncMock(return_value=[])
    monkeypatch.setattr(api, "resolve_user_roles", roles)
    monkeypatch.setattr(rbac, "resolve_user_roles", roles)
    monkeypatch.setattr(api, "resolve_user_permissions", AsyncMock(return_value=[]))
    repo = PagePermissionRepository
    for method in ("list_rollouts", "list_user_grants", "list_role_grants"):
        monkeypatch.setattr(repo, method, AsyncMock(return_value=[]))
    monkeypatch.setattr(repo, "active_page_keys", AsyncMock(return_value=set()))
    monkeypatch.setattr(
        PagePermissionService, "is_super_admin", AsyncMock(return_value=False)
    )
    app = FastAPI()
    app.include_router(api.user_router, prefix="/api/v1/identity")
    app.dependency_overrides[get_db] = lambda: None
    app.dependency_overrides[deps.get_current_user] = lambda: user
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        for _ in range(2):
            response = await client.get("/api/v1/identity/me")
            assert response.status_code == 200
            body = response.json()
            assert body["code"] == 200 and body["meta"] is None
            assert body["data"]["id"] == str(user.id)
            assert body["data"]["page_permissions"] == []
        assert roles.await_count == 2
        app.dependency_overrides[deps.get_current_user] = lambda: None
        assert (await client.get("/api/v1/identity/me")).status_code == 401


@pytest.mark.asyncio
async def test_menu_projection_observes_parent_changes():
    parent, leaf = uuid4(), uuid4()
    key = "hr:employee-management:profile"
    rows = [
        (parent, None, "hr", "HR", "directory", "/hr", "active", False),
        (leaf, parent, key, "员工", "menu", "/hr/profile", "active", False),
    ]
    result = Mock()
    result.tuples.return_value.all.return_value = rows
    db = AsyncMock()
    db.execute.return_value = result
    repo = PagePermissionRepository()
    assert await repo.active_page_keys(db) == {key}
    assert await repo.active_page_keys(db) == {key}
    rows[0] = (*rows[0][:-2], "disabled", False)
    assert await repo.active_page_keys(db) == set()
    assert db.execute.await_count == 3
    assert "component_path" not in str(db.execute.await_args.args[0])


def test_guard_reuses_first_route_and_respects_method(monkeypatch):
    app = FastAPI()
    path = "/api/v1/hr/employees"

    @app.get(path, dependencies=[Depends(deps.require_module_view("hr"))])
    async def employees():
        return []

    route = next(r for r in app.routes if isinstance(r, APIRoute))
    match = Mock(wraps=route.matches)
    monkeypatch.setattr(route, "matches", match)
    scope = {"type": "http", "path": path, "app": app, "method": "GET"}
    request = Request(scope)
    assert permission_middleware._matches_registered_route(request)
    assert permission_middleware._has_module_access_dependency(request, "hr")
    assert not permission_middleware._has_module_access_dependency(request, "other")
    assert match.call_count == 1
    wrong = Request({**scope, "method": "POST", "state": {}})
    assert permission_middleware._matches_registered_route(wrong)
    assert not permission_middleware._has_module_access_dependency(wrong, "hr")
    absent = Request({**scope, "path": path + "/missing", "state": {}})
    assert not permission_middleware._matches_registered_route(absent)
