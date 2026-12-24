from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.core.exceptions import NotFoundException
from app.modules.agent.schemas import AgentToolExecuteRequest
from app.modules.agent.tools import ToolExecutor
from app.modules.production import agent_tools as tools
from app.modules.production.models import ProductionPlan
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.schemas import EffectivePageGrantOut, PageDataScopeInput


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("handler", "model", "dependency", "method", "extra", "expected"),
    [
        (
            "list_batches",
            "BatchListInput",
            "ProductionService",
            "get_batches",
            {"batch_no": "B-2026"},
            {"batch_no": "B-2026", "skip": 5, "limit": 5},
        ),
        (
            "list_plans",
            "PlanListInput",
            "ProductionService",
            "get_plans",
            {"product_name": "多拉"},
            {"product_name": "多拉", "skip": 5, "limit": 5},
        ),
        (
            "list_pressure_records",
            "PressureListInput",
            "PressureService",
            "list_records",
            {"area": "A"},
            {"area": "A", "page": 2, "page_size": 5},
        ),
        (
            "list_label_verifications",
            "LabelListInput",
            "LabelVerificationService",
            "list_verifications",
            {"batch_number": "B-2026"},
            {"batch_number": "B-2026", "page": 2, "page_size": 5},
        ),
    ],
)
async def test_queries_forward_filters_and_pagination(
    monkeypatch,
    handler,
    model,
    dependency,
    method,
    extra,
    expected,
):
    query = AsyncMock(return_value=([], 12))
    service = SimpleNamespace(**{method: query})
    db = object()

    def constructor(session):
        assert session is db
        return service

    monkeypatch.setattr(tools, dependency, constructor)
    data = getattr(tools, model)(page=2, page_size=5, **extra)
    result = await getattr(tools, handler)(SimpleNamespace(db=db), data)
    assert result == {"data": [], "meta": {"page": 2, "page_size": 5, "total": 12}}
    assert query.await_count == 1
    for key, value in expected.items():
        assert query.await_args.kwargs[key] == value


@pytest.mark.asyncio
async def test_missing_or_inaccessible_batch_is_not_exposed(monkeypatch):
    query = AsyncMock(return_value=None)
    monkeypatch.setattr(
        tools, "ProductionService", lambda db: SimpleNamespace(get_batch=query)
    )
    batch_id = uuid4()
    with pytest.raises(NotFoundException):
        await tools.get_batch(
            SimpleNamespace(db=object()), tools.BatchIdInput(batch_id=batch_id)
        )
    query.assert_awaited_once_with(batch_id)


@pytest.mark.asyncio
async def test_batch_detail_serializes_uuid_and_dates(monkeypatch):
    batch_id = uuid4()
    now = datetime(2026, 10, 10, tzinfo=UTC)
    row = tools.BatchResponse(
        id=batch_id,
        batch_no="B-2026",
        product_code="P001",
        status="in_progress",
        created_at=now,
        updated_at=now,
    )
    query = AsyncMock(return_value=row)
    monkeypatch.setattr(
        tools, "ProductionService", lambda db: SimpleNamespace(get_batch=query)
    )
    result = await tools.get_batch(
        SimpleNamespace(db=object()),
        tools.BatchIdInput(batch_id=batch_id),
    )
    assert result["id"] == str(batch_id)
    assert result["created_at"] == "2026-10-10T00:00:00Z"
    assert result["status"] == "in_progress"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("handler", "input_type", "dependency", "method", "filters"),
    [
        (
            "list_sales_plan_details",
            "SalesPlanInput",
            "ProductionService",
            "get_sales_plan_details",
            {"product_name": "多拉菌素", "month": "2026-10"},
        ),
        (
            "list_nonconforming_events",
            "NceInput",
            "NCEService",
            "list_records",
            {"event_type": "停电", "workshop": "102-1"},
        ),
        (
            "list_shift_logs",
            "ShiftLogInput",
            "ShiftLogService",
            "list_records",
            {"shift": "night", "date_from": "2026-10-01"},
        ),
        (
            "list_shift_handovers",
            "HandoverInput",
            "ShiftHandoverService",
            "list_records",
            {"position": "操作员", "date_to": "2026-10-10"},
        ),
    ],
)
async def test_completion_tools_use_matching_service_and_bounded_query(
    monkeypatch,
    handler,
    input_type,
    dependency,
    method,
    filters,
):
    query = AsyncMock(return_value=([], 15))
    monkeypatch.setattr(
        tools, dependency, lambda db: SimpleNamespace(**{method: query})
    )
    data = getattr(tools, input_type)(page=2, page_size=5, **filters)
    result = await getattr(tools, handler)(SimpleNamespace(db=object()), data)
    assert result == {"data": [], "meta": {"page": 2, "page_size": 5, "total": 15}}
    for key, value in filters.items():
        assert query.await_args.kwargs[key] == value
    assert query.await_args.kwargs["page_size"] == 5


def test_ipc_summary_validates_actual_values_and_declares_no_persistence():
    from app.modules.production.ipc_schemas import IpcAnalysisInput
    from app.modules.production.ipc_service import IpcAnalysisService

    data = IpcAnalysisInput(
        samples=[
            {
                "stage": "seed",
                "tank": "A",
                "sampling_time": "2026-10-10T08:00:00Z",
                "ph": 6.5,
                "residual_sugar": 2,
            },
            {
                "stage": "fermentation",
                "tank": "A",
                "sampling_time": "2026-10-10T09:00:00Z",
                "ph": 7,
                "residual_sugar": 0,
            },
            {
                "stage": "fermentation",
                "tank": "B",
                "sampling_time": "2026-10-10T09:00:00Z",
            },
        ]
    )
    result = IpcAnalysisService.summarize(data)
    assert result.sample_count == 3
    assert result.seed_count == 1 and result.fermentation_count == 2
    assert result.tank_count == 2
    assert (result.ph_min, result.ph_max) == (6.5, 7)
    assert (result.residual_sugar_min, result.residual_sugar_max) == (0, 2)
    assert result.persisted is False and result.source == "user_supplied"
    result = IpcAnalysisService.summarize(IpcAnalysisInput(samples=[data.samples[2]]))
    assert result.ph_min is None and result.residual_sugar_min is None


@pytest.mark.parametrize(
    "invalid",
    [{"ph": 15}, {"ph": float("nan")}, {"residual_sugar": -1}, {"stage": "release"}],
)
def test_invalid_ipc_samples_are_rejected(invalid):
    from pydantic import ValidationError

    from app.modules.production.ipc_schemas import IpcAnalysisInput

    sample = {"stage": "seed", "tank": "A", "sampling_time": "2026-10-10T08:00:00Z"}
    with pytest.raises(ValidationError):
        IpcAnalysisInput(samples=[{**sample, **invalid}])


async def test_production_statistics_query_full_range_through_tool_executor(
    db_session, monkeypatch,
):
    product = f"统计样本-{uuid4()}"
    period_a = date(2026, 10, 1)
    period_b = date(2026, 11, 30)
    db_session.add_all([
        *[
            ProductionPlan(
                product_name=product, plan_date=period_a, workshop="A车间",
                unit="kg", planned_yield=2, actual_completion=1, remarks="明细" * 200,
            )
            for _ in range(125)
        ],
        ProductionPlan(
            product_name=product, plan_date=period_b, workshop="B车间",
            unit="kg", planned_yield=4,
        ),
        ProductionPlan(
            product_name=product, plan_date=period_b, workshop="B车间",
            unit="批", planned_yield=2, actual_completion=1,
        ),
        ProductionPlan(
            product_name=product, plan_date=period_b, workshop="A车间",
            unit="kg", planned_yield=2, actual_completion=2,
        ),
        ProductionPlan(
            product_name=product, plan_date=date(2026, 12, 1), workshop="外部车间",
        ),
        ProductionPlan(
            product_name=product, plan_date=period_b, workshop="已删除车间",
            is_deleted=True,
        ),
    ])
    await db_session.flush()
    operation = "production.get_plan_statistics"
    user = SimpleNamespace(id=uuid4(), role="user")
    grant = EffectivePageGrantOut(
        page_key="production:plan:sales-plan", module_code="production",
        permissions=["access", "query"],
        data_scope=PageDataScopeInput(scope_type="not_applicable"), source="user",
    )
    grants = AsyncMock(return_value=[grant])
    monkeypatch.setattr(PagePermissionService, "effective_grants", grants)
    executor = ToolExecutor(
        repo=SimpleNamespace(create_tool_call=AsyncMock(), finish_tool_call=AsyncMock())
    )
    monkeypatch.setattr(
        executor, "_resolve_identity", AsyncMock(return_value=(None, user.id, user)),
    )
    monkeypatch.setattr(executor, "_check_catalog_enabled", AsyncMock())
    monkeypatch.setattr(executor, "_check_access_scope", AsyncMock())
    audit = AsyncMock()
    monkeypatch.setattr(executor, "_write_audit", audit)

    def request(page, *, group_by_month=True, workshop=None):
        return AgentToolExecuteRequest.model_validate({
            "operation": operation,
            "params": {
                "date_from": period_a.isoformat(), "date_to": period_b.isoformat(),
                "product_name": product, "page": page, "page_size": 2,
                "group_by_month": group_by_month, "workshop": workshop,
            },
            "subject": {
                "tenant_id": "default", "user_id": user.id, "source": "internal",
            },
        })

    first = await executor.execute(db_session, request=request(1))
    assert first.ok and not first.requires_confirmation
    assert first.meta["page_key"] == grant.page_key
    data = first.data
    assert data["matching_plans"] == 128
    assert data["meta"] == {"page": 1, "page_size": 2, "total": 4, "has_more": True}
    assert data["data"][0] == {
        "month": "2026-10-01", "workshop": "A车间", "unit": "kg",
        "plan_count": 125, "planned_count": 125, "actual_count": 125,
        "planned_yield": 250.0, "actual_completion": 125.0, "completion_rate": 0.5,
    }
    assert data["data"][1]["workshop"] == "A车间"
    assert data["data"][1]["month"] == "2026-11-01"
    second = await executor.execute(db_session, request=request(2))
    assert second.data["matching_plans"] == 128
    assert second.data["meta"] == {
        "page": 2, "page_size": 2, "total": 4, "has_more": False,
    }
    b_kg, b_batch = second.data["data"]
    assert b_kg["workshop"] == "B车间" and b_kg["unit"] == "kg"
    assert b_kg["actual_completion"] is None and b_kg["completion_rate"] is None
    assert b_batch["unit"] == "批" and b_batch["completion_rate"] == 0.5
    empty = await executor.execute(db_session, request=request(3))
    assert empty.data["data"] == [] and empty.data["meta"]["total"] == 4
    assert empty.data["matching_plans"] == 128
    workshop = await executor.execute(
        db_session, request=request(1, group_by_month=False, workshop="A车间"),
    )
    assert workshop.data["matching_plans"] == 126
    assert workshop.data["meta"]["total"] == 1
    assert workshop.data["data"][0]["month"] is None
    assert workshop.data["data"][0]["actual_completion"] == 127.0
    no_match = await executor.execute(db_session, request=request(1, workshop="未匹配"))
    assert no_match.data["data"] == [] and no_match.data["matching_plans"] == 0
    assert no_match.data["meta"]["total"] == 0
    assert audit.await_args.kwargs["status_value"] == "succeeded"

    grants.return_value = [grant.model_copy(update={"permissions": ["access"]})]
    with pytest.raises(HTTPException) as denied:
        await executor.execute(db_session, request=request(1))
    assert denied.value.status_code == 403
    assert audit.await_args.kwargs["status_value"] == "failed"


def test_production_statistics_rejects_invalid_date_range():
    with pytest.raises(ValidationError, match="结束日期"):
        tools.ProductionPlanStatisticsInput(
            date_from=date(2026, 12, 1), date_to=date(2026, 11, 1),
        )


@pytest.mark.asyncio
async def test_sales_repository_preserves_filter_scope_and_pagination():
    from sqlalchemy.dialects import postgresql

    from app.modules.production.repository import ProductionRepository

    count = AsyncMock(return_value=7)
    query = AsyncMock(return_value=SimpleNamespace(all=lambda: []))
    result = await ProductionRepository(
        SimpleNamespace(scalar=count, scalars=query)
    ).get_sales_plan_details(
        page=2,
        page_size=5,
        product_name="多拉菌素",
        month="2026-10",
    )
    assert result == ([], 7)
    for mock in (count, query):
        compiled = mock.await_args.args[0].compile(dialect=postgresql.dialect())
        assert "is_deleted IS false" in str(compiled)
        assert "多拉菌素" in compiled.params.values()
        assert "2026-10" in compiled.params.values()
    compiled = query.await_args.args[0].compile(dialect=postgresql.dialect())
    assert "LIMIT" in str(compiled) and "OFFSET" in str(compiled)


def test_production_tool_bindings_cover_scheduling_and_business_pages():
    from app.modules.agent.tool_registration import ensure_agent_tools_registered
    from app.modules.agent.tools import tool_registry
    from app.platform.identity.page_policy import PAGES_BY_MODULE, api_binding_for_route

    ensure_agent_tools_registered()
    editable = tool_registry.require(
        "production.create_plan",
    ).runtime_editable
    assert set(editable) == {
        "workshop", "product_name", "plan_date",
        "remarks",
    }
    specs = [s for s in tool_registry.list() if s.module == "production"]
    reads = [spec for spec in specs if not spec.write]
    assert len(reads) == 14
    assert tool_registry.require("production.get_plan_trend").page_keys == (
        "production:plan:sales-plan",
    )
    assert {spec.name for spec in specs if spec.write} == {"production.create_plan"}
    assert tool_registry.require("production.list_scheduling_drafts").page_keys == (
        "production:plan:auto-scheduling",
    )
    statistics = tool_registry.require("production.get_plan_statistics")
    assert statistics.page_keys == ("production:plan:sales-plan",)
    assert statistics.result_kind == "statistics"
    assert not statistics.confirmation_required and statistics.risk_level == "low"
    binding = api_binding_for_route(statistics.method, f"/api/v1{statistics.path}")
    assert binding is not None and binding.permission == "query"
    assert statistics.page_keys == binding.page_keys
    covered = {key for spec in reads for key in spec.page_keys}
    pages = {page.page_key for page in PAGES_BY_MODULE["production"]}
    assert covered <= pages
    # Personal dialogues and review records must stay behind the FA page checks.
    assert pages - covered == {"production:anomalies", "production:insights"}
    assert all("/production/insights" not in spec.path for spec in specs)
    assert all(not spec.human_decision_required for spec in reads)
