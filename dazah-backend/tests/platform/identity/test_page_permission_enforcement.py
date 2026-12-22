from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.platform.identity import deps, page_policy, rbac
from app.platform.identity.page_permission_repository import (
    ActiveMenuPage,
    PagePermissionRepository,
)
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.schemas import EffectivePageGrantOut, PageDataScopeInput


@pytest.fixture(autouse=True)
def admin_mutation_lock(monkeypatch):
    # These route unit tests use a fake session; the real lock is covered by
    # test_authorization_core with independent PostgreSQL transactions.
    for module in ("api", "rbac_api"):
        monkeypatch.setattr(
            f"app.platform.identity.{module}.lock_authorization_actor",
            AsyncMock(side_effect=lambda db, actor: actor),
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("module", "page", "method", "suffix", "action"),
    [
        (
            "hr",
            "hr:contracts:contract-approval-results",
            method,
            "contracts/approval-callback",
            decision,
        )
        for method in ("GET", "POST")
        for decision in ("approve", "reject")
    ]
    + [
        (
            "quality",
            "quality:deviations:deviation-workbench",
            "PUT",
            "deviation-workbench/settings",
            "sync_config",
        ),
        (
            "procurement",
            "purchasing:contract-generation:contract-generation-hardware",
            "POST",
            "contracts/group-message/recall",
            "delete",
        ),
    ],
)
async def test_risk_grant_is_checked_on_each_request(
    monkeypatch: pytest.MonkeyPatch,
    module: str,
    page: str,
    method: str,
    suffix: str,
    action: str,
) -> None:
    grant = EffectivePageGrantOut(
        page_key=page,
        module_code=module,
        permissions=["access", "query", "operate"],
        sensitive_actions=[],
        data_scope=PageDataScopeInput(scope_type="all"),
        source="role",
    )
    monkeypatch.setattr(
        PagePermissionService, "effective_grants", AsyncMock(return_value=[grant])
    )
    app = FastAPI()
    user = SimpleNamespace(id=uuid4(), role="user")
    app.dependency_overrides[deps.get_current_user] = lambda: user
    app.dependency_overrides[get_db] = lambda: AsyncMock()
    path = f"/api/v1/{module}/{suffix}"

    @app.api_route(
        path, methods=[method], dependencies=[Depends(deps.require_module_view(module))]
    )
    async def protected() -> bool:
        return True

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-Dazah-Page-Key": page},
    ) as client:

        async def request(decision: str) -> int:
            if method == "GET":
                return (await client.get(path, params={"action": decision})).status_code
            return (
                await client.request(method, path, json={"action": decision})
            ).status_code

        assert await request(action) == 403
        grant.sensitive_actions = [action]
        assert await request(action) == 200
        if module == "hr":
            assert await request("reject" if action == "approve" else "approve") == 403
            assert await request("unknown") == 422
        grant.sensitive_actions = []
        assert await request(action) == 403


@pytest.mark.asyncio
async def test_monitoring_backfill_requires_explicit_sync_grant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.environment import monitoring_api

    db = AsyncMock()
    grant = EffectivePageGrantOut(
        page_key="environment:monitoring",
        module_code="environment",
        permissions=["access", "query", "operate"],
        sensitive_actions=[],
        data_scope=PageDataScopeInput(scope_type="all"),
        source="role",
    )
    monkeypatch.setattr(
        PagePermissionService, "effective_grants", AsyncMock(return_value=[grant])
    )
    sync = AsyncMock(return_value=8)
    monkeypatch.setattr(monitoring_api, "upstream_service", AsyncMock())
    monkeypatch.setattr(monitoring_api, "backfill_minute_day", sync)
    app = FastAPI()
    app.include_router(
        monitoring_api.router,
        prefix="/api/v1/environment",
        dependencies=[Depends(deps.require_module_view("environment"))],
    )
    user = SimpleNamespace(id=uuid4())
    app.dependency_overrides[deps.get_current_user] = lambda: user
    app.dependency_overrides[get_db] = lambda: db
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-Dazah-Page-Key": grant.page_key},
    ) as client:
        path = "/api/v1/environment/monitoring/backfill?mn=test&day=2026-01-01"
        assert (await client.post(path)).status_code == 403
        sync.assert_not_awaited()
        grant.sensitive_actions = ["sync_config"]
        response = await client.post(path)
        assert response.status_code == 200
        assert response.json()["data"] == {"saved": 8}
        sync.assert_awaited_once()


@pytest.mark.asyncio
async def test_http_enforcement_uses_exact_route_and_page_binding(monkeypatch):
    user = SimpleNamespace(id=uuid4())

    async def grants(*args, **kwargs):
        return [
            EffectivePageGrantOut(
                page_key="hr:employee-management:profile",
                module_code="hr",
                permissions=["access", "query", "operate"],
                sensitive_actions=[],
                data_scope=PageDataScopeInput(scope_type="department_tree"),
                source="user",
            )
        ]

    monkeypatch.setattr(PagePermissionService, "effective_grants", grants)
    # Test an absent contract explicitly; the real employee route is now reviewed.
    monkeypatch.setattr(page_policy, "PAGE_API_BINDINGS", ())
    app = FastAPI()
    app.dependency_overrides[deps.get_current_user] = lambda: user
    app.dependency_overrides[get_db] = lambda: None
    app.dependency_overrides[deps.get_settings] = lambda: SimpleNamespace(
        effective_module_access_mode="roles"
    )

    @app.get(
        "/api/v1/hr/employees/{employee_id}",
        dependencies=[Depends(deps.require_module_view("hr"))],
    )
    async def employee(employee_id: str):
        return {"id": employee_id}

    headers = {"X-Dazah-Page-Key": "hr:employee-management:profile"}
    path = "/api/v1/hr/employees/one"
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await client.get(path)).status_code == 400
        # Same-module context cannot authorize an unregistered endpoint.
        assert (await client.get(path, headers=headers)).status_code == 403
        binding = page_policy.PageApiBinding(
            route_path="/api/v1/hr/employees/{employee_id}",
            method="GET",
            page_keys=("hr:employee-management:profile",),
            permission="query",
            scope_adapter="test_department_adapter",
        )
        monkeypatch.setattr(page_policy, "PAGE_API_BINDINGS", (binding,))
        response = await client.get(path, headers=headers)
        assert response.status_code == 200
        assert response.json() == {"id": "one"}
        other_page = next(
            page.page_key
            for page in page_policy.PAGES_BY_MODULE["hr"]
            if page.page_key != "hr:employee-management:profile"
        )
        response = await client.get(path, headers={"X-Dazah-Page-Key": other_page})
        assert response.status_code == 403
        assert "不允许调用" in response.json()["detail"]
        # Duplicate contracts must not silently select the first entry.
        monkeypatch.setattr(page_policy, "PAGE_API_BINDINGS", (binding, binding))
        assert (await client.get(path, headers=headers)).status_code == 403
        app.dependency_overrides[deps.get_current_user] = lambda: None
        assert (await client.get(path, headers=headers)).status_code == 401


def test_incomplete_first_batch_cannot_be_published(monkeypatch):
    monkeypatch.setattr(page_policy, "PAGE_API_BINDINGS", ())
    for module in page_policy.FIRST_BATCH_MODULES:
        assert page_policy.page_api_catalog_gaps(module)


def test_role_department_union_includes_own_department():
    assert PagePermissionService._merge_role_scopes(
        {"department_tree", "departments"},
        {"od-selected"},
        own_department_ids={"od-own"},
    ) == ("departments", ["od-own", "od-selected"])


@pytest.mark.asyncio
async def test_empty_role_grant_does_not_expand_other_role_scope(monkeypatch):
    roles = [
        SimpleNamespace(id=uuid4(), name="读取", code="reader"),
        SimpleNamespace(id=uuid4(), name="空授权", code="empty"),
    ]

    async def resolve_roles(*args):
        return roles

    class Repo:
        async def active_page_keys(self, db):
            return set(page_policy.PAGES_BY_KEY)

        async def list_role_grants(self, *args, **kwargs):
            return [
                SimpleNamespace(
                    page_key="hr:employee-management:profile",
                    role_id=role.id,
                    permissions=["query"] if index == 0 else [],
                    sensitive_actions=[],
                    scope_type="department_tree" if index == 0 else "all",
                    department_ids=[],
                )
                for index, role in enumerate(roles)
            ]

        async def list_user_grants(self, *args, **kwargs):
            return []

    monkeypatch.setattr(rbac, "resolve_user_roles", resolve_roles)
    service = PagePermissionService(repo=Repo())
    grants = await service.effective_grants(None, user=SimpleNamespace(id=uuid4()))
    assert grants[0].data_scope.scope_type == "department_tree"
    assert grants[0].source_role_names == ["读取"]


@pytest.mark.asyncio
async def test_preview_expires_after_permission_change_with_same_user_counts(
    monkeypatch,
):
    user = SimpleNamespace(id=uuid4(), grant_version=1)

    class Repo:
        async def active_page_keys(self, db):
            return set(page_policy.PAGES_BY_KEY)

        async def active_menu_page_catalog(self, db):
            return [
                ActiveMenuPage(
                    key=page.page_key,
                    name=page.page_name,
                    route_path=page.route_path,
                    root_key=page.page_key.split(":", 1)[0],
                )
                for page in page_policy.PAGES_BY_KEY.values()
            ]

        async def get_rollout(self, *args, **kwargs):
            return None

        async def list_active_users(self, *args, **kwargs):
            return [user]

        async def list_role_grants(self, *args, **kwargs):
            return []

        async def list_user_grants_for_users(self, *args, **kwargs):
            return []

    async def grants(*args, **kwargs):
        return []

    monkeypatch.setattr(PagePermissionService, "effective_grants", grants)
    monkeypatch.setattr(
        rbac, "resolve_users_roles", AsyncMock(return_value={user.id: []})
    )
    service = PagePermissionService(repo=Repo())
    before = await service.rollout_preview(None, module_code="hr")
    user.grant_version += 1
    after = await service.rollout_preview(None, module_code="hr")
    assert before.user_count == after.user_count
    assert before.users_without_access == after.users_without_access
    assert before.preview_hash != after.preview_hash
    # Unrelated modules' tool pages are not falsely reported as invalid HR bindings.
    assert not any("工具页面绑定无效" in gap for gap in after.catalog_gaps)


@pytest.mark.asyncio
async def test_role_management_http_rejects_indirect_self_escalation(monkeypatch):
    from app.platform.identity import rbac_api

    # A delegated permission manager is not a full system administrator.
    actor = SimpleNamespace(id=uuid4(), role="user")
    role = SimpleNamespace(id=uuid4(), code="hr_manager", grant_version=1)

    async def get_role(*args, **kwargs):
        return role

    async def actor_roles(*args, **kwargs):
        return [role]

    monkeypatch.setattr(PagePermissionRepository, "get_role_for_update", get_role)
    monkeypatch.setattr(rbac_api, "resolve_user_roles", actor_roles)
    app = FastAPI()
    app.include_router(rbac_api.rbac_router, prefix="/api/v1/identity")
    app.dependency_overrides[rbac_api.require_identity_admin] = lambda: actor
    app.dependency_overrides[get_db] = lambda: None
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.put(
            f"/api/v1/identity/admin/roles/{role.id}/page-permissions",
            json={
                "expected_grant_version": 1,
                "grants": [],
                "reason": "尝试调整本人角色",
            },
        )
        assert response.status_code == 403
        assert "本人所属角色" in response.json()["detail"]


@pytest.mark.asyncio
async def test_department_mapping_and_profile_cannot_self_escalate(monkeypatch):
    from app.platform.identity import api, rbac_api

    actor = SimpleNamespace(
        id=uuid4(),
        role="admin",
        department="采购部",
        feishu_department_ids='["own-department"]',
    )
    monkeypatch.setattr(
        PagePermissionService, "is_super_admin", AsyncMock(return_value=False)
    )
    monkeypatch.setattr(
        api.PermissionGrantRepository,
        "get_user_for_update",
        AsyncMock(return_value=actor),
    )
    app = FastAPI()
    app.include_router(rbac_api.rbac_router, prefix="/api/v1/identity")
    app.include_router(api.user_router, prefix="/api/v1/identity")
    app.dependency_overrides[deps.get_current_user] = lambda: actor
    # The routes under test enforce business rules beyond authentication; the
    # system-administrator gate itself is covered by test_ordinary_administrator_access.
    app.dependency_overrides[rbac_api.require_identity_admin] = lambda: actor
    app.dependency_overrides[deps.require_system_admin] = lambda: actor
    app.dependency_overrides[get_db] = lambda: None
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        for target in (
            {"department_name": "采购部"},
            {"feishu_department_id": "own-department"},
        ):
            response = await client.post(
                "/api/v1/identity/admin/dept-rules",
                json={"role_id": str(uuid4()), **target},
            )
            assert response.status_code == 403
            assert "本人部门" in response.json()["detail"]
        response = await client.put(
            f"/api/v1/identity/users/{actor.id}", json={"department": "高权限部门"}
        )
        assert response.status_code == 403
        assert "授权关联部门" in response.json()["detail"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("updates", "changed"),
    [
        ({"department": "质量部"}, True),
        ({"department": None}, True),
        ({"status": "disabled"}, True),
        ({"role": "admin", "reason": "测试角色变更"}, True),
        ({"department": "采购部"}, False),
        ({"name": "更新姓名"}, False),
    ],
)
async def test_user_context_changes_expire_authorization_snapshots(
    monkeypatch, updates, changed
):
    from app.platform.identity import api

    actor = SimpleNamespace(id=uuid4(), role="admin")
    user = SimpleNamespace(
        id=uuid4(),
        name="采购员",
        role="user",
        status="active",
        department="采购部",
        grant_version=7,
    )
    db = SimpleNamespace(flush=AsyncMock(), commit=AsyncMock())
    outbox = AsyncMock()
    audit = AsyncMock()
    permissions_changed = AsyncMock()
    scope_changed = AsyncMock()
    monkeypatch.setattr(
        api.PermissionGrantRepository,
        "get_user_for_update",
        AsyncMock(return_value=user),
    )
    monkeypatch.setattr(api.PermissionGrantRepository, "create_outbox_event", outbox)
    monkeypatch.setattr(api, "record_audit_log", audit)
    monkeypatch.setattr(api, "publish_permissions_changed", permissions_changed)
    monkeypatch.setattr(api, "publish_data_scope_changed", scope_changed)
    monkeypatch.setattr(api, "resolve_user_roles", AsyncMock(return_value=[]))
    app = FastAPI()
    app.include_router(api.user_router, prefix="/api/v1/identity")
    app.dependency_overrides[deps.get_current_user] = lambda: actor
    # user_router management endpoints require a system (not ordinary) admin.
    app.dependency_overrides[deps.require_system_admin] = lambda: actor
    app.dependency_overrides[get_db] = lambda: db
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.put(f"/api/v1/identity/users/{user.id}", json=updates)
    assert response.status_code == 200
    assert user.grant_version == (8 if changed else 7)
    assert outbox.await_count == int(changed)
    assert audit.await_count == int(changed)
    assert db.commit.await_count == int(changed)
    if changed:
        assert outbox.call_args.kwargs["grant_version"] == 8
        assert outbox.call_args.kwargs["user_id"] == user.id
        permissions_changed.assert_awaited_once_with(user.id)
        scope_changed.assert_awaited_once_with("user", user.id)
    else:
        permissions_changed.assert_not_awaited()
        scope_changed.assert_not_awaited()


def test_production_summary_route_bound_to_overview_page():
    """生产汇总只读端点绑定到生产概览页（query 权限 + dashboard 适配）。"""
    binding = page_policy.api_binding_for_route(
        "GET", "/api/v1/production/production-summary"
    )
    assert binding is not None
    assert binding.page_keys == ("production:overview",)
    assert binding.permission == "query"
    assert binding.scope_adapter == "production.dashboard"


def test_sales_plan_details_get_route_covers_overview_and_sales_plan_pages():
    """销售计划明细读取同时授权产销计划页与生产概览页。"""
    binding = page_policy.api_binding_for_route(
        "GET", "/api/v1/production/sales-plan-details"
    )
    assert binding is not None
    assert "production:overview" in binding.page_keys
    assert "production:plan:sales-plan" in binding.page_keys


def test_plans_get_route_covers_overview_and_sales_plan_pages():
    """/plans 读取同时授权产销计划页与生产概览页，写操作不受影响。"""
    binding = page_policy.api_binding_for_route("GET", "/api/v1/production/plans")
    assert binding is not None
    assert "production:overview" in binding.page_keys
    assert "production:plan:sales-plan" in binding.page_keys


def test_sales_plan_details_get_route_covers_overview_page():
    """销售计划明细读取授权产销计划页与生产概览页（概览产销计划卡按月取数）。"""
    binding = page_policy.api_binding_for_route(
        "GET", "/api/v1/production/sales-plan-details"
    )
    assert binding is not None
    assert "production:plan:sales-plan" in binding.page_keys
    assert "production:overview" in binding.page_keys
    assert binding.scope_adapter == "production.plan"


def test_fl_board_route_bound_to_overview_page():
    """FL 氟苯尼考看板读取绑定到生产概览页（query 权限 + dashboard 适配）。"""
    binding = page_policy.api_binding_for_route(
        "GET", "/api/v1/production/fl-board"
    )
    assert binding is not None
    assert binding.page_keys == ("production:overview",)
    assert binding.permission == "query"
    assert binding.scope_adapter == "production.dashboard"


def test_board_preferences_routes_bound_to_overview_page():
    """看板个人偏好读写绑定概览页（query 口径：看板可见即可自定义）。"""
    for method in ("GET", "POST"):
        binding = page_policy.api_binding_for_route(
            method, "/api/v1/production/board-preferences"
        )
        assert binding is not None
        assert binding.page_keys == ("production:overview",)
        assert binding.permission == "query"
        assert binding.scope_adapter == "production.dashboard"


def test_feishu_sync_config_routes_cover_overview_page():
    """概览页承载 FL 同步设置入口，飞书同步配置写端点授权生产概览页。"""
    binding = page_policy.api_binding_for_route(
        "PUT", "/api/v1/production/feishu-configs"
    )
    assert binding is not None
    assert "production:overview" in binding.page_keys
    assert binding.permission == "operate"
    assert binding.sensitive_action == "sync_config"
    assert binding.scope_adapter == "production.feishu"


@pytest.mark.parametrize(
    ("method", "suffix"),
    [
        ("POST", "/config"),
        ("POST", "/config/test"),
        ("POST", "/{table_id}/sync"),
    ],
)
def test_schedule_feishu_routes_follow_scheduling_visibility(method, suffix):
    binding = page_policy.api_binding_for_route(
        method, f"/api/v1/production/feishu/schedule{suffix}"
    )
    assert binding is not None
    assert binding.page_keys == ("production:plan:scheduling",)
    assert binding.permission == "query"
    assert binding.sensitive_action is None


def test_overview_delete_action_name_is_batch_specific():
    """概览页 delete 动作文案对应产量记录删除/检修标注解除，不误读为删页面。"""
    actions = page_policy._sensitive_actions(
        "production:overview", "/api/v1/production/batch-actuals", "生产概览"
    )
    delete = [item for item in actions if item.key == "delete"]
    assert delete, "概览页应保留 delete 敏感动作定义"
    assert delete[0].name == "删除产量记录 / 解除检修标注"


def test_hr_feishu_apps_route_bound_to_settings_page():
    """/feishu-settings/apps 读取双应用配置，绑定到 HR 设置-飞书页并带数据范围。"""
    binding = page_policy.api_binding_for_route(
        "GET", "/api/v1/hr/feishu-settings/apps"
    )
    assert binding is not None
    assert "hr:hr-settings:hr-settings-feishu" in binding.page_keys
    assert binding.permission == "query"
    assert binding.scope_adapter == "hr.settings"


def test_certificate_analyze_routes_bound_to_cal_external_page():
    """校准证书 AI 识别/重新匹配接口绑定到外部校准检定页（operate 权限）。"""
    for suffix in ("certificate-analyze", "certificate-rematch"):
        binding = page_policy.api_binding_for_route(
            "POST",
            f"/api/v1/quality/instruments/cal-external/{suffix}",
        )
        assert binding is not None, suffix
        assert (
            "quality:inspection:inspection-instruments:"
            "inspection-instruments-cal-external"
        ) in binding.page_keys
        assert binding.permission == "operate"
        assert binding.scope_adapter == "quality.reviewed_resource"


def test_browse_folder_route_removed_from_bindings():
    """遗留服务端弹窗接口 /email/browse-folder 已下线，不再有页面登记。"""
    assert (
        page_policy.api_binding_for_route(
            "POST", "/api/v1/hr/email/browse-folder"
        )
        is None
    )


def test_quality_shared_read_routes_cover_sibling_pages():
    """跨页共享的只读端点同时授权调用页，写操作保持属主页绑定。"""
    binding = page_policy.api_binding_for_route("GET", "/api/v1/quality/capas")
    assert binding is not None
    assert "quality:capas:capa-ledger" in binding.page_keys
    assert "quality:capas:capa-plans" in binding.page_keys
    write_binding = page_policy.api_binding_for_route(
        "POST", "/api/v1/quality/capas"
    )
    assert write_binding is not None
    assert write_binding.page_keys == ("quality:capas:capa-ledger",)

    binding = page_policy.api_binding_for_route(
        "GET", "/api/v1/quality/deviation-report-records"
    )
    assert binding is not None
    assert "quality:deviations:deviation-records" in binding.page_keys
    assert "quality:deviations:deviation-investigations" in binding.page_keys

    # 按 record_id 细分的详情路由与列表共用跨页只读白名单
    # （偏差工作台从报告记录带入详情），写操作仍限报告记录页。
    detail_binding = page_policy.api_binding_for_route(
        "GET", "/api/v1/quality/deviation-report-records/{record_id}"
    )
    assert detail_binding is not None
    assert detail_binding.page_keys == binding.page_keys
    assert "quality:deviations:deviation-workbench" in detail_binding.page_keys
    update_binding = page_policy.api_binding_for_route(
        "PUT", "/api/v1/quality/deviation-report-records/{record_id}"
    )
    assert update_binding is not None
    assert update_binding.page_keys == ("quality:deviations:deviation-records",)

    binding = page_policy.api_binding_for_route(
        "GET", "/api/v1/quality/feishu/validations"
    )
    assert binding is not None
    assert "quality:validation:validation-plans" in binding.page_keys
    for suffix in (
        "equipment-qualification",
        "process-validation",
        "cleaning-validation",
        "other-validations",
    ):
        assert f"quality:validation:{suffix}" in binding.page_keys
    delete_binding = page_policy.api_binding_for_route(
        "DELETE", "/api/v1/quality/feishu/validations/{record_id}"
    )
    assert delete_binding is not None
    assert delete_binding.page_keys == ("quality:validation:validation-plans",)
    assert delete_binding.permission == "operate"
    assert delete_binding.sensitive_action == "delete"
    update_binding = page_policy.api_binding_for_route(
        "PUT", "/api/v1/quality/feishu/validations/{record_id}"
    )
    assert update_binding is not None
    assert update_binding.page_keys == delete_binding.page_keys
    assert update_binding.permission == "operate"


def test_deviation_report_attachment_routes_require_report_page_query():
    from app.platform.identity.quality_api_contract import QUALITY_REVIEWED_API_ROUTES

    for action in ("content", "preview", "thumbnail"):
        path = (
            "/api/v1/quality/deviation-report-records/"
            f"{{record_id}}/attachments/{{file_token}}/{action}"
        )
        assert ("GET", path) in QUALITY_REVIEWED_API_ROUTES
        binding = page_policy.api_binding_for_route("GET", path)
        assert binding is not None
        assert binding.permission == "query"
        assert "quality:deviations:deviation-records" in binding.page_keys


def test_quality_feishu_settings_read_covers_push_ledger_pages():
    """飞书应用配置读取授权四个业务推送页（响应仅含掩码密钥），写入仍仅设置页。"""
    binding = page_policy.api_binding_for_route(
        "GET", "/api/v1/quality/feishu-settings/app"
    )
    assert binding is not None
    assert binding.permission == "query"
    assert set(binding.page_keys) == {
        "quality:quality-settings",
        "quality:deviations:deviation-records",
        "quality:deviations:deviation-investigations",
        "quality:oos-oot:oos-oot-report-records",
        "quality:oos-oot:oos-oot-investigation-push",
    }
    write_binding = page_policy.api_binding_for_route(
        "PUT", "/api/v1/quality/feishu-settings/app"
    )
    assert write_binding is not None
    assert write_binding.page_keys == ("quality:quality-settings",)


def test_quality_module_landing_routes_resolve_reviewed_alias():
    """变更控制与仪器管理目录页路由解析到评审别名页，仪表盘绑定包含别名页。"""
    assert (
        page_policy.page_key_for_route("/quality/change")
        == "quality:change:change-ledger"
    )
    assert (
        page_policy.page_key_for_route("/quality/inspection/instruments")
        == "quality:inspection:inspection-instruments:"
        "inspection-instruments-equipment"
    )
    # 子页面路由不受目录别名影响，仍按最长前缀解析到叶子页。
    assert (
        page_policy.page_key_for_route("/quality/change/ledger")
        == "quality:change:change-ledger"
    )
    assert (
        page_policy.page_key_for_route(
            "/quality/inspection/instruments/equipment"
        )
        == "quality:inspection:inspection-instruments:"
        "inspection-instruments-equipment"
    )
    dashboard = page_policy.api_binding_for_route(
        "GET", "/api/v1/quality/instruments/dashboard"
    )
    assert dashboard is not None
    assert (
        "quality:inspection:inspection-instruments:"
        "inspection-instruments-equipment"
    ) in dashboard.page_keys
    stats = page_policy.api_binding_for_route(
        "GET", "/api/v1/quality/statistics/changes"
    )
    assert stats is not None
    assert "quality:change:change-ledger" in stats.page_keys


def test_all_enabled_directory_routes_resolve_to_real_permission_pages():
    def walk(nodes):
        for node in nodes:
            if node.get("disabled"):
                continue
            children = node.get("children") or []
            if children and node.get("path"):
                key = page_policy.page_key_for_route(node["path"])
                assert key in page_policy.PAGES_BY_KEY, node["path"]
            walk(children)

    for module in page_policy.SEED_MENUS:
        if not module.get("disabled"):
            walk(module.get("children") or [])


def test_deviation_dashboard_context_uses_the_statistics_grant():
    key = page_policy.page_key_for_route("/quality/deviations")
    binding = page_policy.api_binding_for_route(
        "GET", "/api/v1/quality/statistics/deviations"
    )
    assert key == "quality:deviations:deviation-ledger"
    assert binding is not None and key in binding.page_keys


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "granted_key,permissions,expected",
    [
        ("quality:deviations:deviation-ledger", ["access", "query"], 200),
        ("quality:deviations:deviation-ledger", ["access"], 403),
        ("quality:deviations:deviation-records", ["access", "query"], 403),
    ],
)
async def test_deviation_directory_api_context_preserves_grant_scope(
    monkeypatch, granted_key, permissions, expected
):
    user = SimpleNamespace(id=uuid4(), role="user")

    async def grants(*args, **kwargs):
        return [
            EffectivePageGrantOut(
                page_key=granted_key,
                module_code="quality",
                permissions=permissions,
                sensitive_actions=[],
                data_scope=PageDataScopeInput(scope_type="all"),
                source="user",
            )
        ]

    monkeypatch.setattr(PagePermissionService, "effective_grants", grants)
    app = FastAPI()
    app.dependency_overrides[deps.get_current_user] = lambda: user
    app.dependency_overrides[get_db] = lambda: None
    app.dependency_overrides[deps.get_settings] = lambda: SimpleNamespace(
        effective_module_access_mode="roles"
    )

    @app.get(
        "/api/v1/quality/statistics/deviations",
        dependencies=[Depends(deps.require_module_view("quality"))],
    )
    async def statistics():
        return {"count": 1}

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            "/api/v1/quality/statistics/deviations",
            headers={
                "X-Dazah-Page-Path": "/quality/deviations",
            },
        )
        assert response.status_code == expected


def test_oos_report_attachment_routes_require_report_page_query():
    from app.platform.identity.quality_api_contract import QUALITY_REVIEWED_API_ROUTES

    for action in ("content", "preview", "thumbnail"):
        path = (
            "/api/v1/quality/oos-oot/report-records/"
            f"{{record_id}}/attachments/{{file_token}}/{action}"
        )
        assert ("GET", path) in QUALITY_REVIEWED_API_ROUTES
        binding = page_policy.api_binding_for_route("GET", path)
        assert binding is not None
        assert binding.permission == "query"
        assert binding.page_keys == ("quality:oos-oot:oos-oot-report-records",)
