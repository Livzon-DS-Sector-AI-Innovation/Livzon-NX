from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.modules.agent.runtime_experience import query_tool
from app.modules.agent.schemas import AgentToolExecuteRequest
from app.modules.agent.tool_registration import ensure_agent_tools_registered
from app.modules.agent.tools import ToolExecutor, tool_registry
from app.modules.energy import agent_tools
from app.modules.energy.ledger_workbook import MonthlyWorkbookSummary
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.page_policy import api_binding_for_route
from app.platform.identity.schemas import EffectivePageGrantOut, PageDataScopeInput

OPERATION = "energy.get_monthly_report"


def test_energy_provider_uses_the_current_report_permission():
    ensure_agent_tools_registered()
    assert {spec.name for spec in tool_registry.list() if spec.module == "energy"} == {
        OPERATION, "energy.get_electricity_trend", "energy.get_electricity_forecast",
    }
    assert not [spec for spec, _ in tool_registry.excluded() if spec.module == "energy"]
    spec = query_tool(OPERATION)
    assert spec is not None
    assert spec.permission_key == "module.agent.read"
    assert spec.page_keys == ("energy:reports",)
    assert not spec.confirmation_required
    binding = api_binding_for_route(spec.method, f"/api/v1{spec.path}")
    assert binding is not None
    assert binding.permission == "query"
    assert set(spec.page_keys) <= set(binding.page_keys)
    assert api_binding_for_route("GET", "/api/v1/energy/overview") is None


@pytest.mark.parametrize("params", [{"month": 13}, {"year": 1999}, {"page_size": 11}])
def test_monthly_energy_report_rejects_invalid_filters(params):
    with pytest.raises(ValidationError):
        agent_tools.MonthlyEnergyReportInput.model_validate(
            {"year": 2026, "month": 10, **params}
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "page_key", ["energy:reports", "energy:entry", "energy:analysis"]
)
async def test_energy_monthly_report_uses_executor_permissions_and_audit(
    monkeypatch, page_key
):
    user = SimpleNamespace(id=uuid4(), role="user")
    db = AsyncMock()
    request = AgentToolExecuteRequest.model_validate(
        {
            "operation": OPERATION,
            "params": {"year": 2026, "month": 10, "column_key": "6"},
            "subject": {"tenant_id": "local", "user_id": user.id, "source": "internal"},
        }
    )
    grants = AsyncMock(
        return_value=[
            EffectivePageGrantOut(
                page_key=page_key,
                module_code="energy",
                permissions=["access", "query"],
                data_scope=PageDataScopeInput(scope_type="all"),
                source="user",
            )
        ]
    )
    monkeypatch.setattr(PagePermissionService, "effective_grants", grants)
    native_report = AsyncMock(
        return_value=MonthlyWorkbookSummary(
            year=2026,
            month=10,
            dataset="日用量",
            columns=[],
            total_columns=0,
            page=1,
            page_size=10,
        )
    )
    monkeypatch.setattr(
        agent_tools.EnergyWorkbookService, "monthly_summary", native_report
    )
    executor = ToolExecutor(
        repo=SimpleNamespace(create_tool_call=AsyncMock(), finish_tool_call=AsyncMock())
    )
    monkeypatch.setattr(
        executor, "_resolve_identity", AsyncMock(return_value=(None, user.id, user))
    )
    monkeypatch.setattr(executor, "_check_catalog_enabled", AsyncMock())
    monkeypatch.setattr(executor, "_check_access_scope", AsyncMock())
    audit = AsyncMock()
    monkeypatch.setattr(executor, "_write_audit", audit)

    if page_key == "energy:reports":
        result = await executor.execute(db, request=request)
        assert result.ok and not result.requires_confirmation
        assert result.meta["page_key"] == page_key
        assert result.data["dataset"] == "日用量"
        native_report.assert_awaited_once_with(
            2026, 10, "日用量", column_key="6", page=1, page_size=10
        )
        assert audit.await_args.kwargs["status_value"] == "succeeded"
    else:
        with pytest.raises(HTTPException) as exc:
            await executor.execute(db, request=request)
        assert exc.value.status_code == 403
        native_report.assert_not_awaited()
        assert audit.await_args.kwargs["status_value"] == "failed"
