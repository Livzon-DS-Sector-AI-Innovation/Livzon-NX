import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.agent import api
from app.modules.agent.catalog import ToolCatalogService
from app.modules.agent.module_coverage import AgentModuleCoverageService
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
        "/energy/entry",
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
    assert equipment.registered_count == equipment.covered_pages == 0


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
        assert data["personal_count"] == 31
        assert any(
            spec.name == "agent.create_scheduled_reminder" and spec.module is None
            for spec in tool_registry.list()
        )
        assert data["excluded_count"] == 18
        modules = {item["module_code"]: item for item in data["modules"]}
        assert len(modules) == 11
        assert {
            "regulatory_tracker",
            "product",
            "environment",
            "dossier_writer",
        }.isdisjoint(modules)
        assert {"法规追踪", "产品管理", "环保管理", "资料撰写"}.isdisjoint(
            item["module_name"] for item in data["modules"]
        )
        assert sum(item["registered_count"] > 0 for item in data["modules"]) == 9
        administration = modules["administration"]
        active_pages = await PagePermissionRepository().active_page_keys(db_session)
        expected_admin_pages = {"admin:notice", "admin:dormitory"} & active_pages
        assert {
            item["page_key"]
            for item in administration["pages"]
            if item["enabled_count"]
        } == expected_admin_pages
        assert data["total_pages"] == 278 + administration["total_pages"]
        assert data["covered_pages"] == 231 + len(expected_admin_pages)
        assert modules["hr"]["registered_count"] == 22
        offboarding_write = next(
            tool
            for tool in modules["hr"]["tools"]
            if tool["operation"] == "hr.create_offboarding_record"
        )
        assert offboarding_write["state"] == "enabled"
        assert offboarding_write["write"] is True
        assert modules["hr"]["covered_pages"] == 17
        assert modules["hr"]["coverage_percent"] == 100.0
        registration = modules["registration"]
        assert registration["coverage_percent"] == 95.2
        assert registration["covered_pages"] == 20
        assert registration["total_pages"] == 21
        dossier_page = next(
            page
            for page in registration["pages"]
            if page["page_key"] == "registration:dossier-writer"
        )
        assert dossier_page["registered_count"] == 0
        assert modules["warehouse"]["coverage_percent"] == 100.0
        assert modules["warehouse"]["covered_pages"] == 47
        assert modules["production"]["coverage_percent"] == 95.7
        assert {
            page["page_key"]
            for page in modules["production"]["pages"]
            if page["registered_count"] == 0
        } == {"production:anomalies"}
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
        assert [tool["operation"] for tool in energy["tools"]] == [
            "energy.get_monthly_report"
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
        for tool in procurement["tools"]:
            await ToolCatalogService().set_enabled(
                db_session, operation=tool["operation"], enabled=False
            )
        disabled = (await client.get("/agent/control/module-coverage")).json()["data"]
        disabled_procurement = next(
            item for item in disabled["modules"] if item["module_code"] == "procurement"
        )
        assert disabled_procurement["state"] == "disabled"
        assert disabled_procurement["enabled_pages"] == 0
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
