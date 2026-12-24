from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError

from app.core.database import get_db
from app.modules.agent import api
from app.modules.agent.catalog import ToolCatalogService
from app.modules.agent.schemas import AgentToolExecuteRequest
from app.modules.agent.tool_registration import ensure_agent_tools_registered
from app.modules.agent.tools import ToolExecutor, tool_registry
from app.platform.identity import deps
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.page_policy import PAGE_DEFINITIONS
from app.platform.identity.schemas import EffectivePageGrantOut, PageDataScopeInput

OPERATIONS = [
    ("production.list_batches", {}),
    ("production.list_sales_plan_details", {}),
    ("production.list_nonconforming_events", {}),
    ("production.list_shift_logs", {}),
    ("production.list_shift_handovers", {}),
    ("production.get_plan_trend", {}),
    ("production.list_missing_actuals", {}),
    ("research.list_projects", {}),
    ("registration.list_dossiers", {}),
    ("registration.list_dossier_chapters", {"dossier_id": str(uuid4())}),
    ("equipment.get_repeat_repairs", {"workshop": "201-1"}),
    ("energy.get_electricity_trend", {}),
    ("energy.get_electricity_forecast", {}),
    ("warehouse.list_page_records", {"page_key": "raw-detail"}),
    ("procurement.list_material_catalog", {}),
    ("hr.list_employees", {}),
    ("hr.list_departments", {}),
    ("hr.list_contacts", {}),
    ("hr.list_contact_departments", {"status": "1"}),
    ("hr.list_candidates", {}),
    ("hr.list_onboarding", {}),
    ("hr.list_offboarding", {}),
    ("hr.list_position_transfers", {}),
    ("hr.list_contracts", {}),
    ("hr.list_contract_approval_results", {}),
    ("hr.list_new_employee_training", {}),
    ("hr.list_employee_training_summary", {"department": "生产部"}),
    ("hr.list_trainers", {}),
    ("hr.list_position_training", {}),
    ("hr.list_training_plan_tracking", {}),
    ("registration.list_project_ledger", {"sheet_key": "domestic-associated-review"}),
    ("registration.list_authorization_letters", {}),
    ("registration.list_regulatory_documents", {}),
    ("registration.list_inspection_contacts", {}),
    ("registration.list_knowledge_articles", {}),
    ("registration.read_knowledge_article", {"article_id": str(uuid4())}),
    ("quality.list_lab_instruments", {}),
    ("quality.list_documents", {}),
    ("quality.list_deviation_reports", {}),
    ("quality.list_deviation_investigations", {}),
    ("quality.list_historical_deviations", {}),
    ("quality.list_deviation_workbench_reports", {}),
    ("quality.list_lab_item_inbounds", {}),
    ("quality.list_lab_item_outbounds", {}),
    ("quality.list_oos_oot_reports", {}),
    ("quality.list_oos_oot_investigations", {}),
    ("quality.list_oot_ledger", {}),
    ("quality.list_oot_limit_products", {}),
    ("quality.list_product_departments", {}),
    ("quality.list_finished_product_anomalies", {}),
    ("quality.list_qc_validations", {}),
    ("quality.list_validation_reviews", {}),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(("operation", "params"), OPERATIONS)
async def test_registered_module_queries_require_their_own_page_grant(
    monkeypatch, operation, params
):
    ensure_agent_tools_registered()
    spec = tool_registry.require(operation)
    assert not spec.write
    assert spec.permission_key == "module.agent.read"
    page_key = (
        "warehouse:materials:raw-detail"
        if operation == "warehouse.list_page_records"
        else spec.page_keys[0]
    )
    if operation == "hr.list_contact_departments":
        assert spec.page_keys == ("hr:employee-management:feishu-contacts",)
        assert not spec.confirmation_required
    grant = EffectivePageGrantOut(
        page_key=page_key,
        module_code=spec.module,
        permissions=["access", "query"],
        sensitive_actions=[],
        data_scope=PageDataScopeInput(scope_type="department_tree"),
        source="user",
    )
    grants = AsyncMock(return_value=[grant])
    monkeypatch.setattr(PagePermissionService, "effective_grants", grants)
    request = AgentToolExecuteRequest.model_validate(
        {
            "operation": operation,
            "params": params,
            "subject": {"tenant_id": "local", "user_id": uuid4(), "source": "internal"},
            "execution_context": {"page_key": page_key},
        }
    )
    validated = spec.input_model.model_validate(params)
    actor = SimpleNamespace(id=uuid4(), role="user")
    result = await ToolExecutor._resolve_tool_page_grant(
        None,
        spec=spec,
        request=request,
        validated=validated,
        user=actor,
    )
    assert result == grant
    grants.return_value = []
    with pytest.raises(HTTPException) as error:
        await ToolExecutor._resolve_tool_page_grant(
            None,
            spec=spec,
            request=request,
            validated=validated,
            user=actor,
        )
    assert error.value.status_code == 403
    with pytest.raises(ValidationError):
        spec.input_model.model_validate({**params, "page_size": 101})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("requested_page", "expected_status"),
    [(None, None), ("warehouse:materials:raw-summary", 403)],
)
async def test_warehouse_read_resolves_alias_inside_granted_pages(
    monkeypatch, requested_page, expected_status,
):
    detail_page = "warehouse:materials:raw-detail"
    summary_page = "warehouse:materials:raw-summary"
    spec = tool_registry.require("warehouse.list_page_records")
    grants = [
        EffectivePageGrantOut(
            page_key=page, module_code="warehouse", permissions=["access", "query"],
            data_scope=PageDataScopeInput(scope_type="all"), source="user",
        )
        for page in (summary_page, detail_page)
    ]
    monkeypatch.setattr(
        PagePermissionService, "effective_grants", AsyncMock(return_value=grants),
    )
    actor = SimpleNamespace(id=uuid4(), role="user")
    request = AgentToolExecuteRequest.model_validate({
        "operation": spec.name,
        "params": {"page_key": "raw-detail", "page": 2},
        "subject": {"tenant_id": "local", "user_id": actor.id, "source": "web"},
        "execution_context": {"page_key": requested_page},
    })

    async def resolve():
        return await ToolExecutor._resolve_tool_page_grant(
            None, spec=spec, request=request, user=actor,
            validated=spec.input_model.model_validate(request.params),
        )

    if expected_status:
        with pytest.raises(HTTPException) as error:
            await resolve()
        assert error.value.status_code == expected_status
    else:
        assert await resolve() == grants[1]


@pytest.mark.asyncio
async def test_module_coverage_http_projects_new_providers_and_rejects_non_admin(
    monkeypatch,
):
    ensure_agent_tools_registered()
    specs = tool_registry.list()
    rows = [
        SimpleNamespace(
            operation=spec.name,
            status="active",
            admin_enabled=True,
            is_deleted=False,
        )
        for spec in specs
    ]
    db = SimpleNamespace(
        scalar=AsyncMock(return_value=None),
        execute=AsyncMock(
            return_value=SimpleNamespace(
                scalars=lambda: SimpleNamespace(all=lambda: rows),
            )
        )
    )
    actor = SimpleNamespace(
        role="admin", status="active", is_deleted=False, tenant_key="local",
    )
    monkeypatch.setattr(ToolCatalogService, "synchronize", AsyncMock())
    monkeypatch.setattr(
        PagePermissionService,
        "effective_grants",
        AsyncMock(
            return_value=[
                SimpleNamespace(page_key=p.page_key) for p in PAGE_DEFINITIONS
            ],
        ),
    )
    app = FastAPI()
    app.include_router(api.router, prefix="/api/v1/agent")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[deps.get_current_user] = lambda: actor
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/api/v1/agent/control/module-coverage")
        assert response.status_code == 200
        payload = response.json()["data"]
        assert payload["registered_count"] == len(specs)
        modules = {m["module_code"]: m for m in payload["modules"]}
        for code in (
            "production",
            "warehouse",
            "procurement",
            "hr",
            "registration",
            "quality",
        ):
            assert modules[code]["state"] in {"partial", "integrated"}
            assert modules[code]["registered_count"] > 0
        # 采购「物料价格计划查询」页不注册工具，其余保持全量 agent 接入
        assert (
            modules["procurement"]["covered_pages"]
            == modules["procurement"]["total_pages"] - 1
        )
        assert modules["production"]["state"] == "partial"
        assert modules["production"]["covered_pages"] == 22
        assert modules["production"]["total_pages"] == 24
        assert modules["production"]["coverage_percent"] == round(100 * 22 / 24, 1)
        assert modules["production"]["registered_count"] == sum(
            spec.module == "production" for spec in specs
        )
        assert {
            page["page_key"]
            for page in modules["production"]["pages"]
            if page["enabled_count"] == 0
        } == {"production:anomalies", "production:insights"}
        assert modules["warehouse"]["state"] == "integrated"
        assert modules["warehouse"]["covered_pages"] == 47
        assert modules["warehouse"]["total_pages"] == 47
        assert modules["warehouse"]["coverage_percent"] == 100.0
        assert modules["warehouse"]["registered_count"] == 9
        assert all(page["enabled_count"] > 0 for page in modules["warehouse"]["pages"])
        registration = modules["registration"]
        assert registration["state"] == "integrated"
        assert registration["covered_pages"] == 21
        assert registration["total_pages"] == 21
        assert registration["coverage_percent"] == 100.0
        assert registration["registered_count"] == 13
        assert {
            page["page_key"] for page in registration["pages"]
            if page["query_count"] == 0
        } == set()
        assert modules["quality"]["state"] == "integrated"
        assert modules["quality"]["covered_pages"] == 59
        assert modules["quality"]["total_pages"] == 59
        assert modules["quality"]["coverage_percent"] == 100.0
        assert modules["quality"]["registered_count"] == 91
        assert all(page["enabled_count"] > 0 for page in modules["quality"]["pages"])
        assert modules["hr"]["state"] == "integrated"
        assert modules["hr"]["covered_pages"] == 17
        assert modules["hr"]["total_pages"] == 17
        assert modules["hr"]["coverage_percent"] == 100.0
        assert modules["hr"]["registered_count"] == 22
        offboarding = next(
            page
            for page in modules["hr"]["pages"]
            if page["page_key"] == "hr:offboarding"
        )
        assert offboarding["enabled_count"] == 2
        assert all(page["enabled_count"] > 0 for page in modules["hr"]["pages"])
        for code, expected_pages in (
            (
                "safety",
                {
                    "safety:risk-hazard:hazard-inspection:hazard-inspection-ledger",
                    "safety:training-check:safety-check",
                    "safety:ops-safety:work-permits",
                },
            ),
            ("administration", {"admin:notice", "admin:dormitory"}),
        ):
            module = modules[code]
            assert module["state"] == "partial"
            assert module["registered_count"] == (5 if code == "safety" else 3)
            assert module["covered_pages"] == module["enabled_pages"]
            assert module["covered_pages"] == len(expected_pages)
            assert {
                page["page_key"] for page in module["pages"] if page["enabled_count"]
            } == expected_pages
            assert all(not tool["write"] for tool in module["tools"])
        assert payload["covered_pages"] == 241
        actor.role = "user"
        denied = await client.get("/api/v1/agent/control/module-coverage")
        assert denied.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("sections", [None, [], ["MC"], ["sales_plan"]])
async def test_overview_executor_preserves_card_grants_and_resets_context(
    monkeypatch, sections
):
    from app.modules.production.repository import ProductionRepository
    from app.platform.identity.data_scope import (
        current_page_key,
        current_page_visible_sections,
    )

    ensure_agent_tools_registered()
    spec = tool_registry.require("production.list_sales_plan_details")
    query = AsyncMock(return_value=([], 0))
    monkeypatch.setattr(ProductionRepository, "get_sales_plan_details", query)
    grant = EffectivePageGrantOut(
        page_key="production:overview",
        module_code="production",
        permissions=["access", "query"],
        sensitive_actions=[],
        visible_sections=sections,
        data_scope=PageDataScopeInput(scope_type="all"),
        source="user",
    )
    monkeypatch.setattr(
        PagePermissionService, "effective_grants", AsyncMock(return_value=[grant])
    )
    user = SimpleNamespace(id=uuid4(), role="user")
    request = AgentToolExecuteRequest.model_validate(
        {
            "operation": spec.name,
            "subject": {"tenant_id": "local", "user_id": user.id, "source": "internal"},
            "execution_context": {"page_key": "production:overview"},
        }
    )
    page = current_page_key.set("outer-page")
    previous = current_page_visible_sections.set(["outer-section"])
    try:
        invoke = ToolExecutor()._invoke_tool(
            object(),
            spec=spec,
            request=request,
            validated=spec.input_model(),
            session_id=None,
            user_id=user.id,
            user=user,
            agent_service=None,
        )
        if sections is not None and "sales_plan" not in sections:
            with pytest.raises(HTTPException) as error:
                await invoke
            assert error.value.status_code == 403
            query.assert_not_awaited()
        else:
            result = await invoke
            assert result.ok and result.data["meta"]["total"] == 0
            assert result.meta["page_key"] == "production:overview"
            query.assert_awaited_once()
        assert current_page_key.get() == "outer-page"
        assert current_page_visible_sections.get() == ["outer-section"]
    finally:
        current_page_key.reset(page)
        current_page_visible_sections.reset(previous)
