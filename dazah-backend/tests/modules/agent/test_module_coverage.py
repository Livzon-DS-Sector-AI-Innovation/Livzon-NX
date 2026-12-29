import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.agent import api
from app.modules.agent.catalog import ToolCatalogService
from app.modules.agent.module_coverage import AgentModuleCoverageService
from app.modules.agent.runtime_business import write_tool
from app.modules.agent.runtime_experience import query_tool
from app.modules.agent.scenarios import QUESTIONS
from app.modules.agent.schemas import AgentToolSearchRequest
from app.modules.agent.tools import tool_registry
from app.platform.identity import deps
from app.platform.identity.models import User
from app.platform.identity.page_permission_repository import PagePermissionRepository
from app.platform.identity.rbac import seed_menus


@pytest.mark.asyncio
async def test_energy_inventory_excludes_retired_pages(
    db_session: AsyncSession,
) -> None:
    await seed_menus(db_session)
    admin = User(name="能源盘点管理员", role="admin", tenant_key="local")
    db_session.add(admin)
    await db_session.flush()

    inventory = await AgentModuleCoverageService().view(db_session, actor=admin)

    energy = next(
        module for module in inventory.modules if module.module_code == "energy"
    )
    assert {page.route_path for page in energy.pages} == {
        "/energy",
        "/energy/reports",
    }


@pytest.mark.asyncio
async def test_equipment_inventory_uses_current_permission_pages(
    db_session: AsyncSession,
) -> None:
    await seed_menus(db_session)
    admin = User(name="设备盘点管理员", role="admin", tenant_key="local")
    db_session.add(admin)
    await db_session.flush()

    inventory = await AgentModuleCoverageService().view(db_session, actor=admin)
    equipment = next(
        module for module in inventory.modules if module.module_code == "equipment"
    )
    assert {page.page_key for page in equipment.pages} == {
        "equipment:summary",
        "equipment:assets",
        "equipment:maintenance",
        "equipment:inspection",
    }
    assert equipment.registered_count == equipment.web_enabled_count == 4
    assert equipment.covered_pages == equipment.web_enabled_pages == 4


@pytest.mark.asyncio
async def test_module_coverage_http_inventory_disabled_and_admin_boundary(
    db_session: AsyncSession,
) -> None:
    await seed_menus(db_session)
    user = User(name="接入盘点管理员", role="admin", tenant_key="local")
    db_session.add(user)
    await db_session.flush()
    app = FastAPI()
    app.include_router(api.router, prefix="/agent")
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[deps.get_current_user] = lambda: user
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/agent/control/module-coverage")
        assert response.status_code == 200
        data = response.json()["data"]
        assert data["registered_count"] == len(tool_registry.list())
        assert data["personal_count"] == 33
        assert data["web_enabled_count"] == sum(
            bool(query_tool(spec.name) or write_tool(spec.name))
            for spec in tool_registry.list()
        )
        reminders = {tool["operation"]: tool for tool in data["personal_tools"]}
        assert (
            reminders["agent.change_scheduled_reminder"]["web_mode"]
            == "confirmed_write"
        )
        assert reminders["agent.update_automation"]["web_mode"] == "unsupported"
        assert any(
            spec.name == "agent.create_scheduled_reminder" and spec.module is None
            for spec in tool_registry.list()
        )
        assert data["excluded_count"] == 18
        modules = {item["module_code"]: item for item in data["modules"]}
        assert len(modules) == 15
        for code in ("regulatory_tracker", "product", "environment", "dossier_writer"):
            assert modules[code]["state"] == "not_integrated"
        assert sum(item["registered_count"] > 0 for item in data["modules"]) == 11
        administration = modules["administration"]
        active_pages = await PagePermissionRepository().active_page_keys(db_session)
        expected_admin_pages = {"admin:notice", "admin:dormitory"} & active_pages
        assert {
            item["page_key"]
            for item in administration["pages"]
            if item["enabled_count"]
        } == expected_admin_pages
        assert modules["environment"]["total_pages"] == 4
        assert modules["environment"]["covered_pages"] == 0
        hazard_reporting = next(
            page
            for page in modules["safety"]["pages"]
            if page["route_path"] == "/safety/hazard-reporting"
        )
        assert (
            hazard_reporting["page_key"]
            == "safety:risk-hazard:hazard-inspection:hazard-reporting"
        )
        assert hazard_reporting["registered_count"] == 0
        assert data["total_pages"] == 283 + administration["total_pages"]
        assert data["covered_pages"] == 239 + len(expected_admin_pages)
        assert modules["hr"]["registered_count"] == 22
        offboarding_write = next(
            tool
            for tool in modules["hr"]["tools"]
            if tool["operation"] == "hr.create_offboarding_record"
        )
        assert offboarding_write["state"] == "enabled"
        assert offboarding_write["write"] is True
        assert offboarding_write["web_mode"] == "confirmed_write"
        assert modules["hr"]["covered_pages"] == 17
        assert modules["hr"]["coverage_percent"] == 100.0
        registration = modules["registration"]
        assert registration["coverage_percent"] == 100.0
        assert registration["covered_pages"] == 21
        assert registration["total_pages"] == 21
        dossier_page = next(
            page
            for page in registration["pages"]
            if page["page_key"] == "registration:dossier-writer"
        )
        assert dossier_page["registered_count"] == 2
        assert dossier_page["query_count"] == 2
        assert sum(
            any(s["available"] for s in item["scenarios"])
            for item in modules.values()
        ) == 13
        for code, item in modules.items():
            if code in {"environment", "product"}:
                assert item["prerequisite"].startswith("P1")
            else:
                assert item["scenarios"]
                for scenario in item["scenarios"]:
                    assert scenario["available"], scenario
                    assert scenario["source_pages"] and scenario["question"]
                    assert query_tool(scenario["operation"])
            for page in item["pages"]:
                assert page["queries"] or (page["priority"] and page["gap"])
        assert modules["warehouse"]["coverage_percent"] == 100.0
        assert modules["warehouse"]["covered_pages"] == 47
        assert modules["production"]["coverage_percent"] == round(100 * 22 / 24, 1)
        assert {
            page["page_key"]
            for page in modules["production"]["pages"]
            if page["registered_count"] == 0
        } == {"production:anomalies", "production:insights"}
        assert modules["production"]["covered_pages"] == 22
        assert modules["quality"]["registered_count"] == 91
        assert modules["quality"]["covered_pages"] == 59
        assert modules["quality"]["coverage_percent"] == 100.0
        procurement = modules["procurement"]
        assert procurement["registered_count"] == 23
        assert {
            "procurement.get_replenishment_basis",
            "procurement.submit_replenishment",
        } <= {tool["operation"] for tool in procurement["tools"]}
        assert procurement["covered_pages"] <= procurement["total_pages"]
        supplier = next(
            page
            for page in procurement["pages"]
            if page["route_path"] == "/purchasing/supplier"
        )
        assert supplier["registered_count"] >= 2
        assert data["covered_pages"] < sum(
            item["registered_count"]
            for module in data["modules"]
            for item in module["pages"]
        )
        assert all(
            not page["route_path"].startswith("/settings")
            for module in data["modules"]
            for page in module["pages"]
        )
        energy = modules["energy"]
        assert energy["state"] == "partial"
        assert energy["excluded_count"] == 0
        assert sorted(tool["operation"] for tool in energy["tools"]) == [
            "energy.get_electricity_forecast",
            "energy.get_electricity_trend",
            "energy.get_monthly_report",
        ]
        assert {
            page["page_key"] for page in energy["pages"] if page["enabled_count"]
        } == {"energy:reports"}
        decision = next(
            tool
            for tool in procurement["tools"]
            if tool["operation"] == "procurement.reject_purchase_request"
        )
        assert decision["human_decision_required"] is True
        assert decision["web_mode"] == "human_only"
        cap = next(
            tool
            for tool in modules["quality"]["tools"]
            if tool["operation"] == "quality.create_capa"
        )
        assert cap["state"] == "enabled" and cap["web_mode"] == "unsupported"
        assert cap["web_reason"]
        for tool in procurement["tools"]:
            await ToolCatalogService().set_enabled(
                db_session, operation=tool["operation"], enabled=False
            )
        disabled = (await client.get("/agent/control/module-coverage")).json()["data"]
        disabled_procurement = next(
            item for item in disabled["modules"] if item["module_code"] == "procurement"
        )
        assert not any(s["available"] for s in disabled_procurement["scenarios"])
        assert disabled_procurement["state"] == "disabled"
        assert disabled_procurement["enabled_pages"] == 0
        assert disabled_procurement["web_enabled_pages"] == 0
        assert disabled_procurement["web_enabled_count"] == 0
        assert disabled_procurement["covered_pages"] == procurement["covered_pages"]
        before_disabled = sum(
            tool["state"] == "enabled" for tool in procurement["tools"]
        )
        assert disabled["enabled_count"] == data["enabled_count"] - before_disabled
        user.role = "user"
        assert (await client.get("/agent/control/module-coverage")).status_code == 403
        user.role = "admin"
        user.status = "disabled"
        assert (await client.get("/agent/control/module-coverage")).status_code == 403


@pytest.mark.asyncio
async def test_scenario_examples_find_authorized_queries(db_session, monkeypatch):
    await seed_menus(db_session)
    user = User(name="场景检索", role="admin", tenant_key="local")
    db_session.add(user)
    await db_session.flush()
    service = ToolCatalogService()
    await service.synchronize(db_session)
    await service.access_scope.synchronize(db_session, user_id=user.id)

    async def already_synced(_db):
        return None

    monkeypatch.setattr(service, "synchronize", already_synced)
    assert len(QUESTIONS) == 13
    for group in QUESTIONS.values():
        for operation, question in group.items():
            request = AgentToolSearchRequest.model_validate({
                "query": question, "limit": 1,
                "subject": {"user_id": user.id, "tenant_id": "local", "source": "web"},
            })
            hits = await service.search(db_session, request)
            assert [hit.operation for hit in hits] == [operation], question


@pytest.mark.asyncio
async def test_each_ready_module_has_an_executable_read_and_denies_ungranted_users(
    db_session: AsyncSession,
) -> None:
    """Exercise the real gateway, providers and an isolated business database."""
    await seed_menus(db_session)
    admin = User(name="验收管理员", role="admin", tenant_key="local")
    guest = User(name="未获页面权限", role="user", tenant_key="local")
    db_session.add_all([admin, guest])
    await db_session.flush()
    catalog = ToolCatalogService()
    await catalog.synchronize(db_session)
    for user in (admin, guest):
        await catalog.access_scope.synchronize(db_session, user_id=user.id)
    cases = {
        "production.get_plan_trend": {"months": 1},
        "energy.get_electricity_trend": {"months": 1},
        "research.list_projects": {},
        "registration.list_dossiers": {},
        "registration.list_regulatory_documents": {},
        "registration.list_authorization_letters": {},
        "equipment.list_assets": {},
        "safety.list_checks": {},
        "administration.list_notices": {},
        "hr.list_contact_departments": {},
        "procurement.list_suppliers": {},
        "quality.get_deviation_statistics": {},
        "warehouse.get_inventory_summary": {},
    }
    assert all(set(questions).intersection(cases) for questions in QUESTIONS.values())
    app = FastAPI()
    app.include_router(api.router, prefix="/agent")
    app.dependency_overrides[get_db] = lambda: db_session
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        for operation, params in cases.items():
            payload = {"operation": operation, "params": params}
            app.dependency_overrides[deps.get_current_user] = lambda: guest
            denied = await client.post("/agent/control/tools/execute", json=payload)
            assert denied.status_code == 403, operation
            app.dependency_overrides[deps.get_current_user] = lambda: admin
            response = await client.post("/agent/control/tools/execute", json=payload)
            assert response.status_code == 200, operation
            result = response.json()["data"]
            assert result["ok"] and not result["requires_confirmation"], operation
            assert result["data"] is not None, operation
