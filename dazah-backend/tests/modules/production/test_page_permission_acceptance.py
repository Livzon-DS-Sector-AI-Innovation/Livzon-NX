"""Actual production routes must agree with page and decision grants."""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.modules.production import api, dr_schedule_api
from app.modules.production.repository import ProductionRepository
from app.modules.production.service import ProductionService
from app.platform.identity import deps, page_policy
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.schemas import EffectivePageGrantOut, PageDataScopeInput


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "actions,fix_history,status_code",
    [
        (["bulk_import"], False, 200),
        (["bulk_import"], True, 403),
        (["schedule-archive"], True, 403),
        (["bulk_import", "schedule-archive"], True, 200),
        ([], True, 403),
    ],
)
async def test_schedule_history_fix_requires_separate_page_grant(
    monkeypatch, tmp_path, actions, fix_history, status_code
):
    from app.modules.production import schedule_excel_api as schedule
    from app.platform.identity import rbac

    app, _ = acceptance_app(
        schedule.router,
        monkeypatch,
        "production:plan:scheduling",
        actions=actions,
    )
    # A legacy role permission must not override the effective page grant.
    legacy = AsyncMock(return_value=["production:schedule-archive"])
    monkeypatch.setattr(rbac, "resolve_user_permissions", legacy)
    archive = SimpleNamespace(id=uuid4())
    create = AsyncMock(
        return_value=(
            archive,
            {
                "corrected": fix_history,
                "discarded_changes": [],
            },
        )
    )
    parsing = Mock(
        return_value={
            "sheet_name": "排产",
            "rows": [["计划"]],
            "merges": [],
            "col_widths": [],
            "row_count": 1,
            "col_count": 1,
        }
    )
    monkeypatch.setattr(schedule.schedule_excel_service, "create_archive", create)
    monkeypatch.setattr(
        schedule.schedule_excel_service, "parse_workbook_bytes", parsing
    )
    monkeypatch.setattr(
        schedule.schedule_excel_service,
        "serialize_archive",
        Mock(
            return_value={"id": str(archive.id)},
        ),
    )
    monkeypatch.setattr(schedule, "_original_upload_dir", lambda: tmp_path)
    audit = AsyncMock()
    monkeypatch.setattr(schedule, "record_audit_log", audit)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/v1/production/schedule-excel?product=LN",
            headers={"X-Dazah-Page-Key": "production:plan:scheduling"},
            files={
                "file": (
                    "plan.xlsx",
                    b"test",
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
            data={
                "allow_history_fix": str(fix_history).lower(),
                "history_fix_reason": "纠正笔误",
            },
        )
    assert response.status_code == status_code, response.text
    legacy.assert_not_awaited()
    if status_code == 200:
        assert response.json()["code"] == 200
        assert response.json()["data"]["merge"]["corrected"] is fix_history
        assert create.await_args.kwargs["history_fix"] is fix_history
        if fix_history:
            assert audit.await_args.kwargs["extra"]["reason"] == "纠正笔误"
    else:
        parsing.assert_not_called()
        create.assert_not_awaited()
        audit.assert_not_awaited()
        assert list(tmp_path.iterdir()) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("actions", "product"),
    [(["bulk_import"], "MC"), (["bulk_import", "sync_config"], "DR")],
)
async def test_upload_cannot_pause_without_sync_or_product_access(
    monkeypatch, actions, product
):
    from app.modules.production import schedule_excel_api as schedule

    page = "production:plan:scheduling"
    app, _ = acceptance_app(
        schedule.router, monkeypatch, page, actions=actions, visible_sections=["MC"]
    )
    create = AsyncMock()
    monkeypatch.setattr(schedule.schedule_excel_service, "create_archive", create)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            f"/api/v1/production/schedule-excel?product={product}",
            headers={"X-Dazah-Page-Key": page},
            files={"file": ("plan.xls", b"test", "application/vnd.ms-excel")},
            data={"disable_auto_sync": "true"},
        )
    assert response.status_code == 403
    create.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("product", ["MC", "LN", "DR", "FA", "LV", "MV", "TY"])
@pytest.mark.parametrize("restricted", [False, True])
async def test_scheduling_visible_product_list(monkeypatch, product, restricted):
    from app.modules.production import schedule_excel_api as schedule

    app, _ = acceptance_app(
        schedule.router,
        monkeypatch,
        "production:plan:scheduling",
        visible_sections=[product] if restricted else None,
    )
    listing = AsyncMock(return_value=([], 0))
    monkeypatch.setattr(schedule.schedule_excel_service, "list_archives", listing)
    monkeypatch.setattr(
        schedule.schedule_excel_service,
        "list_history_fixes",
        AsyncMock(return_value={}),
    )
    monkeypatch.setattr(
        schedule.schedule_excel_service,
        "count_history_fixes",
        AsyncMock(return_value=0),
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            "/api/v1/production/schedule-excel",
            params={"product": product},
            headers={"X-Dazah-Page-Key": "production:plan:scheduling"},
        )
    assert response.status_code == 200
    assert response.json()["data"] == []
    assert listing.await_args.kwargs["product_code"] == product


@pytest.mark.asyncio
@pytest.mark.parametrize("sections", [["MC"], []])
@pytest.mark.parametrize(
    "operation", ["list", "upload", "detail", "download", "delete"]
)
async def test_scheduling_hidden_product_cannot_access_archives(
    monkeypatch, sections, operation
):
    from app.modules.production import schedule_excel_api as schedule

    app, _ = acceptance_app(
        schedule.router,
        monkeypatch,
        "production:plan:scheduling",
        actions=["delete", "bulk_import", "sensitive_export"],
        visible_sections=sections,
    )
    archive = SimpleNamespace(product_code="LN")
    listing = AsyncMock()
    deleting = AsyncMock()
    parsing = Mock()
    serialization = Mock()
    file_path = Mock()
    monkeypatch.setattr(
        schedule.schedule_excel_service, "get_archive", AsyncMock(return_value=archive)
    )
    monkeypatch.setattr(schedule.schedule_excel_service, "list_archives", listing)
    monkeypatch.setattr(schedule.schedule_excel_service, "delete_archive", deleting)
    monkeypatch.setattr(
        schedule.schedule_excel_service, "parse_workbook_bytes", parsing
    )
    monkeypatch.setattr(
        schedule.schedule_excel_service, "serialize_archive", serialization
    )
    monkeypatch.setattr(schedule, "_ensure_archive_file", file_path)
    headers = {"X-Dazah-Page-Key": "production:plan:scheduling"}
    path = f"/api/v1/production/schedule-excel/{uuid4()}"
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        if operation == "list":
            response = await client.get(
                "/api/v1/production/schedule-excel?product=LN", headers=headers
            )
        elif operation == "upload":
            response = await client.post(
                "/api/v1/production/schedule-excel?product=LN",
                headers=headers,
                files={
                    "file": (
                        "plan.xlsx",
                        b"unused",
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    )
                },
            )
        elif operation == "delete":
            response = await client.delete(path, headers=headers)
        else:
            # Query parameters cannot override the product persisted on the archive.
            response = await client.get(
                path + ("/file" if operation == "download" else "") + "?product=MC",
                headers=headers,
            )
    assert response.status_code == 403
    assert "该产品" in response.json()["detail"]
    listing.assert_not_awaited()
    deleting.assert_not_awaited()
    parsing.assert_not_called()
    serialization.assert_not_called()
    file_path.assert_not_called()


def acceptance_app(
    router, monkeypatch, page_key, actions=(), scope_type="all", visible_sections=None
):
    app = FastAPI()
    app.include_router(
        router,
        prefix="/api/v1/production",
        dependencies=[Depends(deps.require_module_view("production"))],
    )
    session = SimpleNamespace(
        execute=AsyncMock(
            return_value=Mock(fetchone=Mock(return_value=(uuid4(), "pending_approval")))
        ),
        commit=AsyncMock(),
    )
    app.dependency_overrides[get_db] = lambda: session
    app.dependency_overrides[deps.get_current_user] = lambda: SimpleNamespace(
        id=uuid4(), role="user", name="权限验收用户"
    )
    app.dependency_overrides[deps.get_settings] = lambda: SimpleNamespace(
        effective_module_access_mode="all"
    )
    monkeypatch.setattr(
        page_policy,
        "_api_catalog_provider",
        lambda: page_policy.collect_http_route_catalog(app.routes),
    )
    grant = EffectivePageGrantOut(
        page_key=page_key,
        module_code="production",
        permissions=["access", "query", "operate"],
        sensitive_actions=list(actions),
        visible_sections=visible_sections,
        data_scope=PageDataScopeInput(scope_type=scope_type),
        source="user",
    )
    monkeypatch.setattr(
        PagePermissionService, "effective_grants", AsyncMock(return_value=[grant])
    )
    return app, session


@pytest.mark.asyncio
@pytest.mark.parametrize("page_key", ["production:anomalies", "production:overview"])
async def test_anomaly_routes_enforce_product_and_export_grants(monkeypatch, page_key):
    from app.modules.production import schedule_anomaly_api as anomaly

    app, session = acceptance_app(
        anomaly.router, monkeypatch, page_key, visible_sections=["FA"]
    )
    service = anomaly.schedule_anomaly_service
    list_rows = AsyncMock(return_value=([], 0))
    export_rows = AsyncMock(return_value=[])
    record = SimpleNamespace(id=uuid4())
    create = AsyncMock(return_value=record)
    session.refresh = AsyncMock()
    # 登记接口的返回要过响应结构校验，序列化结果得是一条字段齐全的记录
    # （可选字段显式给 None）；接口还会带上登记人、修改人名字，这里用不到
    created_item = {
        **dict.fromkeys(anomaly.ScheduleAnomalyItem.model_fields),
        "id": str(record.id),
        "product_code": "FA",
        "anomaly_type": "other",
        "anomaly_type_label": "其他",
        "event_date": "2026-01-01",
        "reason": "权限验证",
        "created_at": "2026-01-01T08:00:00+08:00",
        "updated_at": "2026-01-01T08:00:00+08:00",
    }
    # 用空汇总验证路由权限，保持批次跟踪和日期汇总所需的字段。
    daily = AsyncMock(
        return_value={
            "product_code": "FA",
            "date_from": "2026-01-01",
            "date_to": "2026-01-31",
            "plan_uploaded_at": None,
            "batches": [],
            "days": [],
            "summary": {
                "status_counts": {},
                "pending_days": 0,
                "change_count": 0,
                "anomaly_count": 0,
            },
        }
    )
    monkeypatch.setattr(anomaly.schedule_daily_service, "build_daily_summary", daily)
    monkeypatch.setattr(service, "list_anomalies", list_rows)
    monkeypatch.setattr(service, "list_anomalies_for_export", export_rows)
    monkeypatch.setattr(service, "create_anomaly", create)
    monkeypatch.setattr(
        service, "serialize_anomaly", lambda row, **_: dict(created_item)
    )
    headers = {"X-Dazah-Page-Key": page_key}
    base = "/api/v1/production/schedule-anomalies"
    body = {
        "batch_no": "FA-1",
        "anomaly_type": "其他",
        "event_date": "2026-01-01",
        "reason": "权限验证",
    }
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        allowed = await client.get(base, headers=headers, params={"product": "FA"})
        assert (allowed.status_code, allowed.json()["data"]) == (200, [])
        denied = await client.get(base, headers=headers, params={"product": "LN"})
        assert denied.status_code == 403
        list_rows.assert_awaited_once()

        denied = await client.post(
            base, headers=headers, json={**body, "product_code": "LN"}
        )
        assert denied.status_code == 403
        create.assert_not_awaited()
        created = await client.post(
            base, headers=headers, json={**body, "product_code": "FA"}
        )
        assert created.status_code == 200
        assert created.json()["data"] == created_item
        assert create.await_args.kwargs["product_code"] == "FA"

        export_path = f"{base}/export"
        denied = await client.get(
            export_path, headers=headers, params={"product": "FA"}
        )
        assert denied.status_code == 403
        assert "高风险" in denied.json()["detail"]
        # 按日期汇总的导出同样是导出授权：没授权时进不到汇总逻辑
        daily_range = {"date_from": "2026-01-01", "date_to": "2026-01-31"}
        daily_params = {**daily_range, "product": "FA"}
        daily_path = f"{base}/daily"
        denied = await client.get(
            f"{daily_path}/export", headers=headers, params=daily_params
        )
        assert denied.status_code == 403
        assert "高风险" in denied.json()["detail"]
        daily.assert_not_awaited()
        grant = (await PagePermissionService().effective_grants(None, user=None))[0]
        grant.sensitive_actions = ["sensitive_export"]
        denied = await client.get(
            export_path, headers=headers, params={"product": "LN"}
        )
        assert denied.status_code == 403
        export_rows.assert_not_awaited()
        exported = await client.get(
            export_path, headers=headers, params={"product": "FA"}
        )
        assert exported.status_code == 200
        assert exported.content.startswith(b"PK")
        assert export_rows.await_args.kwargs["product_code"] == "FA"

        # 有了导出授权，按日期汇总的导出仍只放行可见产品；读取汇总只要 query
        hidden = {**daily_range, "product": "LN"}
        denied = await client.get(
            f"{daily_path}/export", headers=headers, params=hidden
        )
        assert denied.status_code == 403
        daily.assert_not_awaited()
        exported = await client.get(
            f"{daily_path}/export", headers=headers, params=daily_params
        )
        assert exported.status_code == 200
        assert exported.content.startswith(b"PK")
        assert daily.await_args.kwargs["product_code"] == "FA"
        denied = await client.get(daily_path, headers=headers, params=hidden)
        assert denied.status_code == 403
        daily.assert_awaited_once()
        summary = await client.get(daily_path, headers=headers, params=daily_params)
        assert (summary.status_code, summary.json()["data"]["days"]) == (200, [])
        assert summary.json()["data"]["batches"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scope_type,expected",
    [
        ("all", (True, True)),
        ("production_fermentation", (True, False)),
        ("production_extraction", (False, True)),
    ],
)
async def test_overview_uses_real_stage_scope_without_legacy_permission(
    monkeypatch, scope_type, expected
):
    from app.modules.production import fermentation_board_api
    from app.platform.identity import rbac

    app, _ = acceptance_app(
        fermentation_board_api.router,
        monkeypatch,
        "production:overview",
        scope_type=scope_type,
    )
    monkeypatch.setattr(rbac, "resolve_user_permissions", AsyncMock(return_value=[]))
    summary = AsyncMock(return_value={"visible": True})
    monkeypatch.setattr(
        fermentation_board_api.board, "build_production_summary", summary
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            "/api/v1/production/production-summary",
            headers={"X-Dazah-Page-Key": "production:overview"},
        )
    assert response.status_code == 200
    assert response.json()["data"] == {"visible": True}
    assert summary.await_args.kwargs["has_ferm"] is expected[0]
    assert summary.await_args.kwargs["has_extract"] is expected[1]
    # Overview scope alone cannot confer either stage of the pilot product.
    assert summary.await_args.kwargs["product_stages"]["FA"] == (False, False)


@pytest.mark.asyncio
async def test_fa_overview_summary_intersects_the_exact_stage_grants(monkeypatch):
    from app.modules.production import fermentation_board_api
    from app.modules.production.fa_stage_access import FA_FERMENTATION_PAGE

    app, _ = acceptance_app(
        fermentation_board_api.router,
        monkeypatch,
        "production:overview",
        scope_type="all",
        visible_sections=["FA", "MC"],
    )
    grants = PagePermissionService.effective_grants
    overview = grants.return_value[0]
    grants.return_value = [
        overview,
        overview.model_copy(update={"page_key": FA_FERMENTATION_PAGE}),
        overview.model_copy(update={"page_key": "production:batches:workshop-201-2"}),
    ]
    summary = AsyncMock(return_value={"rows": []})
    monkeypatch.setattr(
        fermentation_board_api.board, "build_production_summary", summary
    )
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-Dazah-Page-Key": "production:overview"},
    ) as client:
        response = await client.get("/api/v1/production/production-summary")
    assert response.status_code == 200
    assert summary.await_args.kwargs["product_stages"]["FA"] == (True, False)


@pytest.mark.asyncio
async def test_overview_summary_removes_hidden_product_data(monkeypatch):
    from app.modules.production import fermentation_board_api

    app, _ = acceptance_app(
        fermentation_board_api.router,
        monkeypatch,
        "production:overview",
        visible_sections=["MC"],
    )
    summary = AsyncMock(
        return_value={
            "period": None,
            "rows": [
                {"product_code": "MC", "product_name": "霉酚酸", "alerts": []},
                {
                    "product_code": "FA",
                    "product_name": "L-苯丙氨酸",
                    "alerts": ["secret"],
                },
            ],
        }
    )
    monkeypatch.setattr(
        fermentation_board_api.board, "build_production_summary", summary
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            "/api/v1/production/production-summary",
            headers={"X-Dazah-Page-Key": "production:overview"},
        )
    assert response.status_code == 200
    assert [row["product_code"] for row in response.json()["data"]["rows"]] == ["MC"]


@pytest.mark.asyncio
async def test_overview_rejects_hidden_product_and_sales_plan_requests(monkeypatch):
    from app.modules.production import fermentation_board_api

    app, _ = acceptance_app(
        fermentation_board_api.router,
        monkeypatch,
        "production:overview",
        visible_sections=["MC"],
    )
    loader = AsyncMock()
    monkeypatch.setattr(fermentation_board_api.board, "load_archive_covering", loader)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            "/api/v1/production/fermentation-board?product=FA",
            headers={"X-Dazah-Page-Key": "production:overview"},
        )
    assert response.status_code == 403
    loader.assert_not_awaited()

    app, _ = acceptance_app(
        api.router, monkeypatch, "production:overview", visible_sections=["MC"]
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            "/api/v1/production/sales-plan-details?month=2026-09",
            headers={"X-Dazah-Page-Key": "production:overview"},
        )
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_overview_line_status_omits_hidden_products(monkeypatch):
    from app.modules.production import fermentation_board_api

    app, _ = acceptance_app(
        fermentation_board_api.router,
        monkeypatch,
        "production:overview",
        visible_sections=["MC"],
    )
    monkeypatch.setattr(
        fermentation_board_api.board,
        "get_line_halted_map",
        AsyncMock(return_value={"MC": True, "FA": True}),
    )
    monkeypatch.setattr(
        fermentation_board_api.board,
        "latest_line_halt_events",
        AsyncMock(return_value={}),
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            "/api/v1/production/production-line-status",
            headers={"X-Dazah-Page-Key": "production:overview"},
        )
    assert response.status_code == 200
    assert response.json()["data"]["halted"] == ["MC"]


@pytest.mark.asyncio
async def test_overview_plan_list_requires_an_allowed_product(monkeypatch):
    app, _ = acceptance_app(
        api.router, monkeypatch, "production:overview", visible_sections=["MC"]
    )
    plans = AsyncMock(return_value=([], 0))
    monkeypatch.setattr(ProductionService, "get_plans", plans)
    headers = {"X-Dazah-Page-Key": "production:overview"}
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        allowed = await client.get(
            "/api/v1/production/plans?product_name=霉酚酸", headers=headers
        )
        denied = await client.get(
            "/api/v1/production/plans?product_name=L-苯丙氨酸", headers=headers
        )
        unfiltered = await client.get("/api/v1/production/plans", headers=headers)
    assert allowed.status_code == 200
    assert allowed.json()["data"] == []
    assert denied.status_code == 403
    assert unfiltered.status_code == 403
    plans.assert_awaited_once()


@pytest.mark.asyncio
async def test_shared_batch_route_rejects_hidden_product_context(monkeypatch):
    app, _ = acceptance_app(
        api.router, monkeypatch, "production:overview", visible_sections=["MC"]
    )
    listing = AsyncMock(return_value=([], 0))
    monkeypatch.setattr(ProductionRepository, "get_batches", listing)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            "/api/v1/production/batches?product_code=FA",
            headers={"X-Dazah-Page-Key": "production:overview"},
        )
    assert response.status_code == 403
    listing.assert_not_awaited()


@pytest.mark.asyncio
async def test_extraction_scope_cannot_change_fermentation_actuals(monkeypatch):
    from app.modules.production import fermentation_board_api

    app, _ = acceptance_app(
        fermentation_board_api.router,
        monkeypatch,
        "production:overview",
        scope_type="production_extraction",
    )
    save = AsyncMock()
    monkeypatch.setattr(fermentation_board_api.board, "upsert_batch_actual", save)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/v1/production/fermentation-batch-actuals",
            json={"batch_no": "FA26233", "yield_kg": 100},
            headers={"X-Dazah-Page-Key": "production:overview"},
        )
    assert response.status_code == 403
    save.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "/api/v1/production/tank-maintenance", None),
        (
            "POST",
            "/api/v1/production/tank-maintenance",
            {"tank_no": "302A", "reason": "检修"},
        ),
        pytest.param(
            "DELETE",
            f"/api/v1/production/tank-maintenance/{uuid4()}",
            None,
            id="delete-tank-maintenance",
        ),
        pytest.param(
            "DELETE",
            f"/api/v1/production/fermentation-batch-actuals/{uuid4()}",
            None,
            id="delete-fermentation-batch-actual",
        ),
        (
            "POST",
            "/api/v1/production/fermentation-month-capacity",
            {"planned_capacity_kg": 1000},
        ),
    ],
)
async def test_extraction_scope_rejects_fermentation_only_operations(
    monkeypatch, method, path, body
):
    from app.modules.production import fermentation_board_api

    app, _ = acceptance_app(
        fermentation_board_api.router,
        monkeypatch,
        "production:overview",
        scope_type="production_extraction",
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.request(
            method,
            path,
            json=body,
            headers={"X-Dazah-Page-Key": "production:overview"},
        )

    assert response.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "page_key", ["production:overview", "production:batches:workshop-201-3"]
)
async def test_remaining_production_pages_can_load_their_batch_selector(
    monkeypatch, page_key
):
    app, _ = acceptance_app(api.router, monkeypatch, page_key)
    listing = AsyncMock(return_value=([], 0))
    monkeypatch.setattr(ProductionRepository, "get_batches", listing)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            "/api/v1/production/batches", headers={"X-Dazah-Page-Key": page_key}
        )
    assert response.status_code == 200
    assert response.json()["data"] == []
    listing.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "actions,approve,expected",
    [
        (["approve"], True, 200),
        (["approve"], False, 403),
        (["reject"], False, 200),
        (["reject"], True, 403),
        ([], True, 403),
    ],
)
async def test_receiving_decision_requires_its_own_action(
    monkeypatch, actions, approve, expected
):
    key = "production:batches:workshop-201-3"
    app, session = acceptance_app(dr_schedule_api.router, monkeypatch, key, actions)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/v1/production/dr/schedule/tasks/ACCEPTANCE-BATCH/approve",
            json={"approve": approve},
            headers={"X-Dazah-Page-Key": key},
        )
    assert response.status_code == expected
    assert session.commit.await_count == (1 if expected == 200 else 0)
    if expected == 200:
        assert response.json()["data"]["approval_status"] == (
            "approved" if approve else "rejected"
        )
    else:
        session.execute.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("sections", [["MC"], []])
@pytest.mark.parametrize(
    "operation", ["validate", "get-constraints", "save-constraints"]
)
async def test_scheduling_hidden_product_cannot_validate_or_configure(
    monkeypatch, sections, operation
):
    """排产校验与约束配置沿用排产页的产品可见性：未授权产品一律 403。"""
    from app.modules.production import schedule_excel_api as schedule

    app, _ = acceptance_app(
        schedule.router,
        monkeypatch,
        "production:plan:scheduling",
        actions=["sync_config"],
        visible_sections=sections,
    )
    archive = SimpleNamespace(product_code="LN", rows=[])
    get_archive = AsyncMock(return_value=archive)
    building = AsyncMock()
    get_constraints = AsyncMock()
    upsert = AsyncMock()
    monkeypatch.setattr(schedule.schedule_excel_service, "get_archive", get_archive)
    monkeypatch.setattr(
        schedule.schedule_validation_service, "build_validation_report", building
    )
    monkeypatch.setattr(
        schedule.schedule_validation_service,
        "get_constraint_setting",
        get_constraints,
    )
    monkeypatch.setattr(
        schedule.schedule_validation_service,
        "upsert_constraint_setting",
        upsert,
    )
    headers = {"X-Dazah-Page-Key": "production:plan:scheduling"}
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        if operation == "validate":
            response = await client.get(
                f"/api/v1/production/schedule-excel/{uuid4()}/validation",
                headers=headers,
            )
        elif operation == "get-constraints":
            response = await client.get(
                "/api/v1/production/schedule-constraints",
                params={"product": "LN"},
                headers=headers,
            )
        else:
            response = await client.post(
                "/api/v1/production/schedule-constraints",
                params={"product": "LN"},
                json={},
                headers=headers,
            )
    assert response.status_code == 403
    assert "该产品" in response.json()["detail"]
    building.assert_not_awaited()
    get_constraints.assert_not_awaited()
    upsert.assert_not_awaited()


def _batch_check_rows(placements):
    days = sorted(placements)
    empty = [""] * len(days)
    return [
        ["2026年11月27日～2026年12月26日103车间FA450T罐排产"],
        ["", "日期", *days],
        ["时间", "罐号", *empty],
        ["种子罐", "", *empty],
        ["罐号", "", *empty],
        ["接种时间", "", *empty],
        ["发酵罐", "", *(placements[day][0] for day in days)],
        ["罐号", "", *(placements[day][1] for day in days)],
        ["移种时间", "", *("21:00" for _ in days)],
        ["放罐", "", *(placements[day][2] for day in days)],
        ["罐号", "", *empty],
        ["放罐时间", "", *empty],
        ["备注", "", *empty],
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("history_visible", [True, False])
async def test_prepublication_batch_check_compares_feishu_and_drafts(
    monkeypatch, history_visible
):
    from datetime import date
    from io import BytesIO

    from openpyxl import Workbook

    from app.modules.production import schedule_batch_number_check as batch_check
    from app.modules.production import schedule_excel_api as schedule

    app, session = acceptance_app(
        schedule.router,
        monkeypatch,
        "production:plan:scheduling",
        visible_sections=["FA"],
    )
    granted = PagePermissionService.effective_grants.return_value
    granted[0].permissions = ["access", "query"]
    if history_visible:
        granted.append(
            EffectivePageGrantOut(
                page_key="production:anomalies",
                module_code="production",
                permissions=["access", "query"],
                visible_sections=["FA"],
                data_scope=PageDataScopeInput(scope_type="all"),
                source="user",
            )
        )
    archive = SimpleNamespace(
        file_name="飞书排产.xlsx",
        sheet_name="当期",
        created_at=datetime(2026, 12, 1, 10),
        rows=_batch_check_rows(
            {
                12: ("FA26001", "302A", ""),
                13: ("FA26002", "303A", ""),
            }
        ),
    )
    latest = AsyncMock(return_value=([(archive, "排产员")], 1))
    monkeypatch.setattr(schedule.schedule_excel_service, "list_archives", latest)
    reductions = AsyncMock(return_value={"FA26003": date(2026, 12, 1)})
    monkeypatch.setattr(batch_check, "latest_recorded_reductions", reductions)

    def workbook(rows):
        wb = Workbook()
        ws = wb.active
        ws.title = "排产草稿"
        for row in rows:
            ws.append(row)
        output = BytesIO()
        wb.save(output)
        wb.close()
        return output.getvalue()

    first = workbook(
        _batch_check_rows(
            {
                12: (" fa26001 ", "302A", ""),
                13: ("FA26002", "303A", ""),
                14: ("FA26003", "304A", "FA26001"),
            }
        )
    )
    second = workbook(
        _batch_check_rows(
            {
                13: ("FA26002", "303A", ""),
                15: ("FA26001", "302A", ""),
            }
        )
    )
    mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/v1/production/schedule-excel/batch-number-check",
            headers={"X-Dazah-Page-Key": "production:plan:scheduling"},
            files=[
                ("draft_files", ("草稿甲.xlsx", first, mime)),
                ("draft_files", ("草稿乙.xlsx", second, mime)),
            ],
        )
    assert response.status_code == 200, response.text
    report = response.json()["data"]
    assert report["checked_batch_count"] == 3
    assert report["checked_reductions"] is history_visible
    assert report["sources"][0]["file_name"] == "飞书排产.xlsx"
    assert report["sources"][0]["archived_by"] == "排产员"
    assert report["sources"][2]["file_name"] == "草稿乙.xlsx"
    assert [row["batch_no"] for row in report["findings"]] == (
        ["FA26001", "FA26003"] if history_visible else ["FA26001"]
    )
    assert report["findings"][0]["conflicting_placements"] is True
    assert [row["planned_date"] for row in report["findings"][0]["occurrences"]] == [
        "2026-12-12",
        "2026-12-12",
        "2026-12-15",
    ]
    if history_visible:
        assert report["findings"][1]["reduction_date"] == "2026-12-01"
        assert report["findings"][1]["conflicting_placements"] is False
        reductions.assert_awaited_once()
    else:
        reductions.assert_not_awaited()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("sections,expected_status", [(["FA"], 422), (["DR"], 403)])
async def test_batch_check_refuses_unreadable_draft_or_unauthorized_product(
    monkeypatch, sections, expected_status
):
    from app.modules.production import schedule_excel_api as schedule

    app, session = acceptance_app(
        schedule.router,
        monkeypatch,
        "production:plan:scheduling",
        visible_sections=sections,
    )
    archives = AsyncMock(return_value=([], 0))
    monkeypatch.setattr(schedule.schedule_excel_service, "list_archives", archives)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/v1/production/schedule-excel/batch-number-check",
            headers={"X-Dazah-Page-Key": "production:plan:scheduling"},
            files={
                "draft_files": (
                    "草稿.xlsx",
                    b"invalid workbook",
                    "application/octet-stream",
                )
            },
        )
    assert response.status_code == expected_status
    if expected_status == 422:
        assert response.json()["detail"]["error_code"] == "SCHEDULE_DRAFT_UNREADABLE"
    else:
        archives.assert_not_awaited()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_schedule_validation_and_constraints_allowed_for_visible_product(
    monkeypatch,
):
    from app.modules.production import schedule_excel_api as schedule

    app, _ = acceptance_app(
        schedule.router,
        monkeypatch,
        "production:plan:scheduling",
        actions=["sync_config"],
        visible_sections=["FA"],
    )
    archive = SimpleNamespace(
        id=uuid4(), product_code="FA", rows=[], created_at="2026-09-30T10:00:00"
    )
    report = {"issues": [], "summary": {"warn": 0, "info": 0}}
    building = AsyncMock(return_value=report)
    get_constraints = AsyncMock(return_value=None)
    saved = SimpleNamespace(
        product_code="FA",
        standard_cycle_hours=61.0,
        cycle_tolerance_hours=4.0,
        max_cycle_hours=72.0,
        turnaround_hours=8.0,
        monthly_dump_target=26,
    )
    upsert = AsyncMock(return_value=saved)
    monkeypatch.setattr(
        schedule.schedule_excel_service,
        "get_archive",
        AsyncMock(return_value=archive),
    )
    monkeypatch.setattr(
        schedule.schedule_validation_service, "build_validation_report", building
    )
    monkeypatch.setattr(
        schedule.schedule_validation_service, "get_constraint_setting", get_constraints
    )
    monkeypatch.setattr(
        schedule.schedule_validation_service, "upsert_constraint_setting", upsert
    )
    headers = {"X-Dazah-Page-Key": "production:plan:scheduling"}
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        validation = await client.get(
            f"/api/v1/production/schedule-excel/{archive.id}/validation",
            headers=headers,
        )
        constraints = await client.get(
            "/api/v1/production/schedule-constraints",
            params={"product": "FA"},
            headers=headers,
        )
        saved_resp = await client.post(
            "/api/v1/production/schedule-constraints",
            params={"product": "FA"},
            json={"standard_cycle_hours": 61, "monthly_dump_target": 26},
            headers=headers,
        )
    assert validation.status_code == 200
    assert validation.json()["data"]["summary"] == {"warn": 0, "info": 0}
    assert constraints.status_code == 200
    assert constraints.json()["data"]["product_code"] == "FA"
    assert saved_resp.status_code == 200
    assert saved_resp.json()["data"]["standard_cycle_hours"] == 61.0
    assert building.await_args.args[1] is archive
    upsert.assert_awaited_once()


@pytest.mark.asyncio
async def test_schedule_validation_rejects_non_fa_product(monkeypatch):
    from app.modules.production import schedule_excel_api as schedule

    app, _ = acceptance_app(
        schedule.router,
        monkeypatch,
        "production:plan:scheduling",
        visible_sections=None,
    )
    archive = SimpleNamespace(product_code="MC", rows=[])
    building = AsyncMock()
    monkeypatch.setattr(
        schedule.schedule_excel_service,
        "get_archive",
        AsyncMock(return_value=archive),
    )
    monkeypatch.setattr(
        schedule.schedule_validation_service, "build_validation_report", building
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            f"/api/v1/production/schedule-excel/{uuid4()}/validation",
            headers={"X-Dazah-Page-Key": "production:plan:scheduling"},
        )
    assert response.status_code == 400
    assert "仅支持 FA" in response.json()["detail"]
    building.assert_not_awaited()


@pytest.mark.asyncio
async def test_save_constraints_maps_value_error_to_400(monkeypatch):
    from app.modules.production import schedule_excel_api as schedule

    app, _ = acceptance_app(
        schedule.router,
        monkeypatch,
        "production:plan:scheduling",
        actions=["sync_config"],
        visible_sections=["FA"],
    )
    monkeypatch.setattr(
        schedule.schedule_validation_service,
        "upsert_constraint_setting",
        AsyncMock(side_effect=ValueError("最大培养周期不能小于标准培养周期")),
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/v1/production/schedule-constraints",
            params={"product": "FA"},
            json={"standard_cycle_hours": 61, "max_cycle_hours": 50},
            headers={"X-Dazah-Page-Key": "production:plan:scheduling"},
        )
    assert response.status_code == 400
    assert "不能小于" in response.json()["detail"]


@pytest.mark.asyncio
@pytest.mark.parametrize("actions,expected", [(["sensitive_export"], 200), ([], 403)])
async def test_schedule_draft_export_requires_sensitive_export(
    monkeypatch, actions, expected
):
    """草稿导出挂 sensitive_export：未授予该敏感动作时 403 且不触发生成。"""
    from app.modules.production import schedule_draft_api as draft_api

    app, _ = acceptance_app(
        draft_api.router,
        monkeypatch,
        "production:plan:auto-scheduling",
        actions=actions,
    )
    archive = SimpleNamespace(rows=[])
    from io import BytesIO

    composing = Mock(return_value=BytesIO(b"PK-draft"))
    monkeypatch.setattr(
        draft_api.board, "load_latest_archive", AsyncMock(return_value=archive)
    )
    monkeypatch.setattr(
        draft_api.validation, "get_constraint_setting", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        draft_api.board, "list_active_maintenance", AsyncMock(return_value=[])
    )
    monkeypatch.setattr(draft_api.draft, "build_draft_workbook", composing)
    monkeypatch.setattr(
        draft_api.draft,
        "upsert_draft_record",
        AsyncMock(return_value=SimpleNamespace(id=uuid4())),
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/v1/production/schedule-drafts/export",
            json={},
            headers={"X-Dazah-Page-Key": "production:plan:auto-scheduling"},
        )
    assert response.status_code == expected
    if expected == 403:
        composing.assert_not_called()
    else:
        composing.assert_called_once()
        assert "attachment" in response.headers["content-disposition"]


@pytest.mark.asyncio
async def test_schedule_draft_generate_happy_path(monkeypatch):
    from app.modules.production import schedule_draft_api as draft_api

    app, _ = acceptance_app(
        draft_api.router,
        monkeypatch,
        "production:plan:auto-scheduling",
        actions=["sensitive_export"],
    )
    archive = SimpleNamespace(rows=[])
    monkeypatch.setattr(
        draft_api.board, "load_latest_archive", AsyncMock(return_value=archive)
    )
    monkeypatch.setattr(
        draft_api.validation, "get_constraint_setting", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        draft_api.board, "list_active_maintenance", AsyncMock(return_value=[])
    )
    monkeypatch.setattr(
        draft_api.draft,
        "upsert_draft_record",
        AsyncMock(return_value=SimpleNamespace(id=uuid4())),
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        ok = await client.post(
            "/api/v1/production/schedule-drafts/generate",
            json={},
            headers={"X-Dazah-Page-Key": "production:plan:auto-scheduling"},
        )
        await client.post(
            "/api/v1/production/schedule-drafts/generate",
            json={},
            headers={"X-Dazah-Page-Key": "production:plan:auto-scheduling"},
        )
    assert ok.status_code == 200
    data = ok.json()["data"]
    assert data["summary"]["transfer_count"] > 0
    assert isinstance(data["days"], list) and len(data["days"]) >= 28
    assert "validation" in data
    # 无 FA 存档时给出业务 4xx，而不是 500
    monkeypatch.setattr(
        draft_api.board, "load_latest_archive", AsyncMock(return_value=None)
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        missing = await client.post(
            "/api/v1/production/schedule-drafts/generate",
            json={},
            headers={"X-Dazah-Page-Key": "production:plan:auto-scheduling"},
        )
        bad_period = await client.post(
            "/api/v1/production/schedule-drafts/generate",
            json={"period_start": "2026-11-27"},
            headers={"X-Dazah-Page-Key": "production:plan:auto-scheduling"},
        )
    assert missing.status_code == 400
    assert "排产存档" in missing.json()["detail"]
    assert bad_period.status_code == 400
    assert "同时提供" in bad_period.json()["detail"]


@pytest.mark.asyncio
async def test_schedule_draft_period_alignment(monkeypatch):
    """起止日期各自对齐所在扎帐周期；跨月分块、超两月拒绝。"""
    from app.modules.production import schedule_draft_api as draft_api

    app, _ = acceptance_app(
        draft_api.router,
        monkeypatch,
        "production:plan:auto-scheduling",
        actions=["sensitive_export"],
    )
    archive = SimpleNamespace(rows=[])
    monkeypatch.setattr(
        draft_api.board, "load_latest_archive", AsyncMock(return_value=archive)
    )
    monkeypatch.setattr(
        draft_api.validation, "get_constraint_setting", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        draft_api.board, "list_active_maintenance", AsyncMock(return_value=[])
    )
    monkeypatch.setattr(
        draft_api.draft,
        "upsert_draft_record",
        AsyncMock(return_value=SimpleNamespace(id=uuid4())),
    )
    headers = {"X-Dazah-Page-Key": "production:plan:auto-scheduling"}
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        aligned = await client.post(
            "/api/v1/production/schedule-drafts/generate",
            json={"period_start": "2026-10-20", "period_end": "2026-11-15"},
            headers=headers,
        )
        overlong = await client.post(
            "/api/v1/production/schedule-drafts/generate",
            json={"period_start": "2026-08-20", "period_end": "2026-11-15"},
            headers=headers,
        )
    assert aligned.status_code == 200
    period = aligned.json()["data"]["summary"]["period"]
    assert period == {"start": "2026-09-27", "end": "2026-11-26"}
    assert overlong.status_code == 400
    assert "不能超过两个月" in overlong.json()["detail"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "actions,expected",
    [(["sensitive_export", "delete"], 200), ([], 403)],
)
async def test_schedule_draft_records_actions_gate(monkeypatch, actions, expected):
    """草稿历史的下载/删除分别挂 sensitive_export/delete 敏感动作。"""
    from app.modules.production import schedule_draft_api as draft_api

    app, session = acceptance_app(
        draft_api.router,
        monkeypatch,
        "production:plan:auto-scheduling",
        actions=actions,
    )
    record = SimpleNamespace(
        id=uuid4(),
        product_code="FA",
        params={},
        params_hash="hash",
        days=[],
        summary={"period": {"start": "2026-11-27", "end": "2026-12-26"}},
        validation={"summary": {"warn": 0}},
        file_name="草稿.xlsx",
        original_path="schedule_drafts/x.xlsx",
        downloaded_at=datetime(2026, 10, 1, 8, 0, 0),
        created_at=datetime(2026, 10, 1, 7, 0, 0),
        created_by=None,
    )
    getting = AsyncMock(return_value=record)
    listing = AsyncMock(return_value=([], 0))
    deleting = AsyncMock()
    monkeypatch.setattr(draft_api.draft, "get_draft_record", getting)
    monkeypatch.setattr(draft_api.draft, "list_draft_records", listing)
    monkeypatch.setattr(draft_api.draft, "soft_delete_draft_record", deleting)
    monkeypatch.setattr(draft_api, "_record_user_name", AsyncMock(return_value=None))
    headers = {"X-Dazah-Page-Key": "production:plan:auto-scheduling"}
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        list_resp = await client.get(
            "/api/v1/production/schedule-drafts/records", headers=headers
        )
        detail = await client.get(
            f"/api/v1/production/schedule-drafts/records/{record.id}",
            headers=headers,
        )
        delete_resp = await client.delete(
            f"/api/v1/production/schedule-drafts/records/{record.id}",
            headers=headers,
        )
    # 列表/详情挂 query：两类授权均可访问
    assert list_resp.status_code == 200
    assert detail.status_code == 200
    # 删除挂 operate+delete
    assert delete_resp.status_code == expected
    if expected == 403:
        deleting.assert_not_awaited()
    else:
        deleting.assert_awaited_once()
