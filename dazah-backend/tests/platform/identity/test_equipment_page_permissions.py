from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.router import api_router
from app.core.database import get_db
from app.core.exceptions import AppException
from app.main import app, app_exception_handler
from app.modules.equipment.api import inspection_feishu, repair_ledger, workshops
from app.platform.identity import deps, page_policy
from app.platform.identity.equipment_api_contract import (
    EQUIPMENT_DEPRECATED_ADMIN_ROUTES,
    EQUIPMENT_RETIRED_API_ROUTES,
)
from app.platform.identity.models import Menu
from app.platform.identity.page_permission_repository import active_menu_page_keys
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.page_route_catalog import load_frontend_page_routes
from app.platform.identity.schemas import EffectivePageGrantOut, PageDataScopeInput


@pytest.mark.parametrize(
    ("method", "path", "page", "permission", "action"),
    [
        ("GET", "/equipment/repair/downtime", "equipment:summary", "query", None),
        ("POST", "/equipment/repair/downtime", "equipment:summary", "operate", None),
        (
            "PUT",
            "/equipment/repair/downtime/{event_id}/impact",
            "equipment:summary",
            "operate",
            None,
        ),
        ("POST", "/production/batch-archives", "production:anomalies", "operate", None),
        (
            "GET",
            "/production/batch-archives/export",
            "production:anomalies",
            "operate",
            "sensitive_export",
        ),
    ],
)
def test_downtime_and_batch_archive_permissions(
    method: str, path: str, page: str, permission: str, action: str | None
) -> None:
    binding = page_policy.api_binding_for_route(method, "/api/v1" + path)
    assert binding is not None
    assert binding.page_keys == (page,)
    assert (binding.permission, binding.sensitive_action) == (permission, action)
    assert binding.scope_adapter in {"equipment.workshop", "production.plan"}


def test_equipment_compatibility_routes_are_deprecated_and_unbound() -> None:
    paths = app.openapi()["paths"]
    actual = page_policy.api_route_catalog("equipment")
    assert actual is not None
    reviewed = {
        (method, path)
        for method, path in actual
        if page_policy.api_binding_for_route(method, path) is None
    }
    assert len(actual) == 91
    assert {
        ("GET", "/api/v1/equipment/inspection/feishu/sync-overview"),
        ("GET", "/api/v1/equipment/repair/sync-overview"),
        ("PUT", "/api/v1/equipment/inspection/feishu/sync-policy/{code}"),
        ("PUT", "/api/v1/equipment/repair/sync-policy/{code}"),
    } <= set(actual)
    assert len(reviewed) == 33
    assert reviewed == EQUIPMENT_DEPRECATED_ADMIN_ROUTES
    assert len(EQUIPMENT_RETIRED_API_ROUTES) == 88
    assert set(actual).isdisjoint(EQUIPMENT_RETIRED_API_ROUTES)
    for method, path in EQUIPMENT_RETIRED_API_ROUTES:
        assert method.lower() not in paths.get(path, {})
    deprecated = {
        (method, path)
        for method, path in actual
        if paths.get(path, {}).get(method.lower(), {}).get("deprecated", False)
    }
    assert deprecated == reviewed
    assert page_policy.page_api_catalog_gaps("equipment") == []


def test_equipment_catalog_reports_unknown_stale_duplicate_and_conflicting_routes(
    monkeypatch,
) -> None:
    actual = page_policy.api_route_catalog("equipment")
    assert actual is not None
    stale = ("GET", "/api/v1/equipment/workshops/all")
    duplicate = ("GET", "/api/v1/equipment/maintenance/plans")
    unknown = ("GET", "/api/v1/equipment/workshops/unknown")
    active = page_policy.api_binding_for_route("GET", "/api/v1/equipment/workshops")
    assert active is not None
    monkeypatch.setattr(
        page_policy,
        "PAGE_API_BINDINGS",
        (*page_policy.PAGE_API_BINDINGS, replace(active, route_path=stale[1])),
    )
    assert page_policy.api_binding_for_route(*stale) is None
    routes = [route for route in actual if route != stale] + [duplicate, unknown]
    catalog = page_policy.ApiRouteCatalog(tuple(routes))
    gaps = page_policy.page_api_catalog_issues("equipment", catalog=catalog).messages()
    for target, reason in (
        (stale, "管理员兼容策略对应的接口已不存在"),
        (stale, "管理员兼容接口不能绑定在用页面"),
        (duplicate, "存在重复业务接口"),
        (unknown, "业务接口未完成有效的页面权限登记"),
    ):
        assert any(" ".join(target) in gap and reason in gap for gap in gaps)


@pytest.mark.asyncio
async def test_equipment_compatibility_http_requires_admin_even_with_page_grant(
    monkeypatch,
) -> None:
    actor = SimpleNamespace(id=uuid4(), role="user")
    grant = EffectivePageGrantOut(
        page_key="equipment:assets",
        module_code="equipment",
        permissions=["access", "query", "operate"],
        sensitive_actions=["delete"],
        visible_sections=["201-1"],
        data_scope=PageDataScopeInput(scope_type="all"),
        source="user",
    )
    effective_grants = AsyncMock(return_value=[grant])
    monkeypatch.setattr(PagePermissionService, "effective_grants", effective_grants)
    list_all = AsyncMock(return_value=[])
    monkeypatch.setattr(workshops.workshop_service, "list_all", list_all)
    test_app = FastAPI()
    test_app.include_router(api_router, prefix="/api/v1")
    test_app.dependency_overrides.update(
        {
            get_db: lambda: None,
            deps.get_current_user: lambda: actor,
            deps.get_settings: lambda: SimpleNamespace(
                effective_module_access_mode="all"
            ),
        }
    )

    async with AsyncClient(
        transport=ASGITransport(app=test_app), base_url="http://test"
    ) as client:
        root = "/api/v1/equipment/workshops"
        headers = {"X-Dazah-Page-Key": "equipment:assets"}
        for context in ({}, headers):
            assert (await client.get(f"{root}/all", headers=context)).status_code == 403
        list_all.assert_not_awaited()
        effective_grants.assert_not_awaited()
        actor.role = "admin"
        response = await client.get(f"{root}/all")
        assert (response.status_code, response.json()["data"]) == (200, [])
        list_all.assert_awaited_once()
        test_app.dependency_overrides[deps.get_current_user] = lambda: None
        assert (await client.get(f"{root}/all", headers=headers)).status_code == 401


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
    test_app.add_exception_handler(AppException, app_exception_handler)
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
    test_app.add_exception_handler(AppException, app_exception_handler)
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
        assert response.status_code == 200
        response = await client.get(f"{base}/devices?workshop=201-2", headers=headers)
        assert response.status_code == 403
        assert devices.await_count == 2
        records = f"{base}/records"
        assert (await client.get(records, headers=headers)).status_code == 403
        grant.visible_sections = []
        assert (await client.get(path, headers=headers)).status_code == 403
        grant.visible_sections = None

        response = await client.get("/api/v1/equipment/equipments", headers=headers)
        assert response.status_code == 403
        assert "不允许调用" in response.json()["detail"]

        grant.permissions = ["access", "query", "operate"]
        sync_path = f"{base}/sync?workshop=201-1"
        assert (await client.post(sync_path, headers=headers)).status_code == 403
        sync.assert_not_awaited()

        grant.sensitive_actions = ["sync_config"]
        grant.visible_sections = ["201-1"]
        denied_sync = f"{base}/sync?workshop=201-2"
        assert (await client.post(denied_sync, headers=headers)).status_code == 403
        denied_config = await client.get(
            f"{base}/config?workshop=201-1", headers=headers
        )
        assert denied_config.status_code == 403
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
    test_app.add_exception_handler(AppException, app_exception_handler)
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
        grant.visible_sections = ["201-1"]
        response = await client.get(records, headers=summary)
        assert response.status_code == 200
        assert read_rows.await_args.kwargs["workshops"] == ["201-1"]
        denied = await client.get(
            records, headers=summary, params={"workshops": "201-1,201-2"}
        )
        assert denied.status_code == 403
        scoped_settings = await client.get(settings, headers=summary)
        assert scoped_settings.json()["data"]["can_edit"] is False
        assert (
            await client.get("/api/v1/equipment/repair/frequency", headers=summary)
        ).status_code == 403
