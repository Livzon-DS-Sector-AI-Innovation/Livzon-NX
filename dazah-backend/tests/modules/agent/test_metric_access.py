from datetime import date
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.modules.agent import api
from app.modules.agent.access_scope import AgentAccessScopeService
from app.modules.agent.catalog import ToolCatalogService
from app.modules.agent.metric_access import permitted_metrics, visible_metrics
from app.modules.energy.ledger_schemas import WorkbookColumn, WorkbookReport
from app.modules.energy.ledger_workbook import EnergyWorkbookService
from app.modules.production.models import ProductionPlan
from app.platform.identity import deps
from app.platform.identity.models import User, UserPageGrant
from app.platform.identity.rbac import seed_menus


@pytest.mark.asyncio
async def test_metric_query_page_scope_and_projection(db_session, monkeypatch):
    await seed_menus(db_session)
    marker = uuid4().hex
    user = User(name="查询", role="user", tenant_key="local")
    denied = User(name="未授权", role="user", tenant_key="local")
    db_session.add_all([user, denied])
    await db_session.flush()
    db_session.add(
        UserPageGrant(
            user_id=user.id,
            page_key="production:plan:sales-plan",
            permissions=["access", "query"],
            scope_type="all",
        )
    )
    db_session.add(
        UserPageGrant(
            user_id=user.id,
            page_key="energy:reports",
            permissions=["access", "query"],
            scope_type="not_applicable",
        )
    )
    db_session.add(
        ProductionPlan(
            plan_date=date(2024, 1, 1),
            workshop=marker,
            product_name="样本",
            unit="kg",
            planned_yield=20,
            actual_completion=10,
        )
    )
    await db_session.flush()
    for actor in (user, denied):
        await AgentAccessScopeService().synchronize(db_session, user_id=actor.id)
    app = FastAPI()
    app.include_router(api.router, prefix="/agent")
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[deps.get_current_user] = lambda: user
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:

        async def call(operation, params):
            return await client.post(
                "/agent/control/tools/execute",
                json={"operation": operation, "params": params},
            )

        async def empty_report(self, year, month, dataset):
            return WorkbookReport(
                year=year,
                month=month,
                dataset=dataset,
                columns=[
                    WorkbookColumn(
                        key="6",
                        label="电日用量",
                        unit="kWh",
                        quantity_kind="electricity",
                        value_kind="usage",
                    )
                ],
                rows=[],
                available_count=0,
                expected_count=0,
            )

        monkeypatch.setattr(EnergyWorkbookService, "report", empty_report)
        forecast = "energy.get_electricity_forecast"
        response = await call(forecast, {})
        assert response.status_code == 200, response.text
        unavailable = response.json()["data"]["data"]["rows"][0]
        assert unavailable["status"] == "unavailable"
        assert unavailable["values"]["预测用电量"] is None
        assert await permitted_metrics(
            db_session, user, [[{"operation": forecast, "metrics": [unavailable]}]]
        ) == {forecast}

        operation = "production.get_plan_trend"
        params = {"workshop": marker, "months": 1, "end_month": "2024-01-01"}
        resp = await call(operation, params)
        assert resp.status_code == 200, resp.text
        payload = resp.json()["data"]
        assert payload["ok"] and not payload["requires_confirmation"]
        result = payload["data"]
        row = result["rows"][0]
        assert row["values"]["完成率(%)"] == 50
        params["history"] = True
        assert (await call(operation, params)).json()["data"]["data"]["rows"] == [row]
        sources = [{"operation": operation, "metrics": [row]}]
        metadata = {
            "grant_version": user.grant_version,
            "metric_tenant": "local",
            "query_sources": sources,
        }
        allowed = await permitted_metrics(db_session, user, [sources])
        assert visible_metrics(metadata, user, allowed)
        assert not visible_metrics(
            {**metadata, "metric_tenant": "foreign"}, user, allowed
        )
        assert not visible_metrics({**metadata, "grant_version": -1}, user, allowed)
        assert not await permitted_metrics(db_session, denied, [sources])
        catalog = ToolCatalogService()
        await catalog.set_enabled(db_session, operation=operation, enabled=False)
        assert not await permitted_metrics(db_session, user, [sources])
        assert (await call(operation, params)).status_code == 409
        await catalog.set_enabled(db_session, operation=operation, enabled=True)
        app.dependency_overrides[deps.get_current_user] = lambda: denied
        assert (await call(operation, params)).status_code == 403
        assert (await call(forecast, {"mode": "versions"})).status_code == 403
