from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.router import api_router
from app.core.database import get_db
from app.modules.equipment.api import inspection_feishu, repair_ledger
from app.platform.identity import deps, page_policy
from app.platform.identity.models import Menu
from app.platform.identity.page_permission_repository import active_menu_page_keys
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.page_route_catalog import load_frontend_page_routes
from app.platform.identity.schemas import EffectivePageGrantOut, PageDataScopeInput


def test_equipment_permission_catalog_matches_workbench_and_existing_menus() -> None:
    pages = page_policy.PAGES_BY_MODULE["equipment"]
    assert [(page.page_key, page.page_name) for page in pages] == [
        ("equipment:summary", "检修汇总"),
        ("equipment:inspection", "设备巡检"),
        ("equipment:maintenance", "设备检修"),
        ("equipment:assets", "设备台账"),
    ]
    root = Menu(id=uuid4(), key="equipment", type="directory", status="active")
    # Existing installations still have the original 检修 menu name and path.
    menus = [root] + [
        Menu(
            id=uuid4(),
            parent_id=root.id,
            key=key,
            name=name,
            route_path=path,
            type="menu",
            status="active",
        )
        for key, name, path in (
            ("equipment:summary", "检修汇总", "/equipment?module=summary"),
            ("equipment:inspection", "设备巡检", "/equipment/inspection"),
            ("equipment:maintenance", "维护保养", "/equipment/maintenance"),
            ("equipment:assets", "设备台账", "/equipment/assets"),
            ("equipment:workshop-admin", "车间管理", "/equipment/workshop-admin"),
        )
    ]
    assert active_menu_page_keys(menus) == {page.page_key for page in pages}
    assert not page_policy.frontend_page_catalog_issues(
        "equipment", load_frontend_page_routes()
    ).messages()


@pytest.mark.parametrize(
    ("method", "route", "page_keys", "permission", "action"),
    [
        (
            "GET",
            "/workshops",
            {"summary", "inspection", "maintenance", "assets"},
            "query",
            None,
        ),
        ("GET", "/inspection/feishu/records", {"inspection"}, "query", None),
        (
            "GET",
            "/inspection/feishu/apps",
            {"inspection", "maintenance"},
            "operate",
            "sync_config",
        ),
        ("GET", "/repair/summary", {"summary"}, "query", None),
        ("GET", "/repair/summary/settings", {"summary"}, "query", None),
        ("GET", "/repair/records", {"summary", "maintenance"}, "query", None),
        (
            "GET",
            "/repair/export",
            {"summary", "maintenance"},
            "operate",
            "sensitive_export",
        ),
        ("GET", "/equipments", {"assets"}, "query", None),
        ("PUT", "/equipments/{equipment_id}", {"assets"}, "operate", None),
        ("DELETE", "/equipments/{equipment_id}", {"assets"}, "operate", "delete"),
    ],
)
def test_equipment_workbench_bindings(method, route, page_keys, permission, action):
    binding = page_policy.api_binding_for_route(method, f"/api/v1/equipment{route}")
    assert binding is not None
    assert set(binding.page_keys) == {f"equipment:{key}" for key in page_keys}
    assert (binding.permission, binding.sensitive_action) == (permission, action)


def test_equipment_workbench_bindings_match_registered_routes() -> None:
    test_app = FastAPI()
    test_app.include_router(api_router, prefix="/api/v1")
    routes = page_policy.collect_http_route_catalog(test_app.routes)
    for binding in page_policy.api_bindings_for_module("equipment"):
        assert routes.count((binding.method, binding.route_path)) == 1
        assert (
            page_policy.api_binding_for_route(binding.method, binding.route_path)
            == binding
        )


@pytest.mark.asyncio
async def test_equipment_workbench_checks_saved_grant_on_real_routes(monkeypatch):
    actor = SimpleNamespace(id=uuid4(), role="user")
    db = SimpleNamespace(commit=AsyncMock())
    grant = EffectivePageGrantOut(
        page_key="equipment:inspection",
        module_code="equipment",
        permissions=["access"],
        data_scope=PageDataScopeInput(scope_type="not_applicable"),
        source="role",
    )
    monkeypatch.setattr(
        PagePermissionService, "effective_grants", AsyncMock(return_value=[grant])
    )
    devices = AsyncMock(return_value=[])
    sync = AsyncMock(return_value=[])
    monkeypatch.setattr(inspection_feishu.mirror, "list_devices", devices)
    monkeypatch.setattr(inspection_feishu.mirror, "sync_all", sync)
    monkeypatch.setattr(
        inspection_feishu.config_service,
        "is_mirror_enabled",
        AsyncMock(return_value=True),
    )
    test_app = FastAPI()
    test_app.include_router(api_router, prefix="/api/v1")
    test_app.dependency_overrides.update(
        {
            get_db: lambda: db,
            deps.get_current_user: lambda: actor,
            deps.get_settings: lambda: SimpleNamespace(
                effective_module_access_mode="roles"
            ),
        }
    )
    headers = {"X-Dazah-Page-Key": grant.page_key}
    base = "/api/v1/equipment/inspection/feishu"
    async with AsyncClient(
        transport=ASGITransport(app=test_app), base_url="http://test"
    ) as client:
        path = f"{base}/devices?workshop=201-1"
        assert (await client.get(path)).status_code == 400
        assert (await client.get(path, headers=headers)).status_code == 403
        devices.assert_not_awaited()

        grant.permissions = ["access", "query"]
        response = await client.get(path, headers=headers)
        assert response.status_code == 200
        assert response.json()["data"] == []

        devices.assert_awaited_once_with(db, "201-1", keyword=None)

        grant.visible_sections = ["201-1"]
        response = await client.get(path, headers=headers)
        assert response.status_code == 403
        assert "数据范围" in response.json()["detail"]
        grant.visible_sections = None

        response = await client.get("/api/v1/equipment/equipments", headers=headers)
        assert response.status_code == 403
        assert "不允许调用" in response.json()["detail"]

        grant.permissions = ["access", "query", "operate"]
        sync_path = f"{base}/sync?workshop=201-1"
        assert (await client.post(sync_path, headers=headers)).status_code == 403
        sync.assert_not_awaited()

        grant.sensitive_actions = ["sync_config"]
        response = await client.post(sync_path, headers=headers)
        assert response.status_code == 200
        assert response.json()["data"] == []
        sync.assert_awaited_once_with(db, "201-1", incremental=True)
        db.commit.assert_awaited_once()

        actor.role = "admin"
        response = await client.get(
            path, headers={"X-Dazah-Page-Key": "equipment:assets"}
        )
        assert response.status_code == 200
        assert response.json()["data"] == []


@pytest.mark.asyncio
async def test_repair_summary_and_workshop_grants_are_independent(monkeypatch):
    actor = SimpleNamespace(id=uuid4(), role="user")
    grant = EffectivePageGrantOut(
        page_key="equipment:maintenance",
        module_code="equipment",
        permissions=["access", "query", "operate"],
        data_scope=PageDataScopeInput(scope_type="not_applicable"),
        source="role",
    )
    monkeypatch.setattr(
        PagePermissionService, "effective_grants", AsyncMock(return_value=[grant])
    )
    read_rows = AsyncMock(return_value=([], 0))
    list_apps = AsyncMock(return_value=[])
    monkeypatch.setattr(inspection_feishu.app_service, "list_apps", list_apps)
    summary_settings = AsyncMock(
        return_value={
            "sort_field": "workshop",
            "sort_order": "ascend",
            "range_key": "30d",
        }
    )
    monkeypatch.setattr(repair_ledger.service, "list_records", read_rows)
    monkeypatch.setattr(repair_ledger.service, "get_summary_settings", summary_settings)
    test_app = FastAPI()
    test_app.include_router(api_router, prefix="/api/v1")
    test_app.dependency_overrides.update(
        {
            get_db: lambda: None,
            deps.get_current_user: lambda: actor,
            deps.get_settings: lambda: SimpleNamespace(
                effective_module_access_mode="roles"
            ),
        }
    )
    workshop = {"X-Dazah-Page-Key": "equipment:maintenance"}
    summary = {"X-Dazah-Page-Key": "equipment:summary"}
    settings = "/api/v1/equipment/repair/summary/settings"
    records = "/api/v1/equipment/repair/records"
    apps = "/api/v1/equipment/inspection/feishu/apps"
    async with AsyncClient(
        transport=ASGITransport(app=test_app), base_url="http://test"
    ) as client:
        assert (await client.get(settings, headers=workshop)).status_code == 403
        assert (await client.get(settings, headers=summary)).status_code == 403
        assert (await client.get(records, headers=workshop)).status_code == 403
        assert (
            await client.get(
                records,
                headers=workshop,
                params={"workshop": "201-1", "workshops": "201-2"},
            )
        ).status_code == 403
        summary_settings.assert_not_awaited()
        read_rows.assert_not_awaited()

        response = await client.get(
            records, headers=workshop, params={"workshop": "201-1"}
        )
        assert response.status_code == 200
        assert response.json()["data"] == []
        assert read_rows.await_args.kwargs["workshop"] == "201-1"

        assert (await client.get(apps, headers=workshop)).status_code == 403
        list_apps.assert_not_awaited()
        grant.sensitive_actions = ["sync_config"]
        response = await client.get(apps, headers=workshop)
        assert response.status_code == 200
        assert response.json()["data"] == []
        list_apps.assert_awaited_once()
        grant.sensitive_actions = []

        grant.page_key = "equipment:summary"
        response = await client.get(settings, headers=summary)
        assert response.status_code == 200
        assert response.json()["data"]["can_edit"] is True
        response = await client.get(records, headers=summary)
        assert response.status_code == 200
        assert response.json()["data"] == []
        assert read_rows.await_args.kwargs["workshop"] is None
        assert (
            await client.get("/api/v1/equipment/repair/frequency", headers=summary)
        ).status_code == 403
