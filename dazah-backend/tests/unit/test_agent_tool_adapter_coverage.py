from __future__ import annotations

import types
import uuid
from datetime import UTC, date, datetime
from enum import Enum
from types import SimpleNamespace as _SimpleNamespace
from typing import Any, Literal, Union, get_args, get_origin
from unittest.mock import AsyncMock

import pytest
from pydantic import BaseModel

from app.modules.agent.tools import tool_registry
from app.modules.procurement import agent_tools as procurement_tools
from app.modules.quality import agent_tools as quality_tools
from app.modules.warehouse import agent_tools as warehouse_tools
from app.modules.warehouse import ws_client as warehouse_ws_client

SimpleNamespace: Any = _SimpleNamespace


class _EmptyResult(BaseModel):
    pass


class _EmptyInput(BaseModel):
    pass


class _ServiceDouble:
    """Return service-shaped empty values while recording every adapter call."""

    def __init__(self: Any, *, tuple_sizes: dict[str, int] | None = None) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self.tuple_sizes = tuple_sizes or {}

    def __getattr__(self: Any, name: str) -> Any:
        async def _call(*args: Any, **kwargs: Any) -> Any:
            self.calls.append((name, args, kwargs))
            tuple_size = self.tuple_sizes.get(name)
            if tuple_size is not None:
                if tuple_size == 2:
                    return [], 0
                if tuple_size == 3:
                    return [], 0, []
            if name.startswith(("list_", "get_parameters")):
                return []
            if name == "get_mapping":
                return None
            return _EmptyResult()

        return _call


def _required_value(annotation: Any, field_name: str) -> Any:
    origin = get_origin(annotation)
    args = get_args(annotation)

    if origin in (Union, types.UnionType):
        concrete = [item for item in args if item is not type(None)]
        return _required_value(concrete[0], field_name) if concrete else None
    if origin is Literal:
        return args[0]
    if origin in (list, set, tuple):
        return origin()
    if origin is dict:
        return {}
    if isinstance(annotation, type) and issubclass(annotation, Enum):
        return next(iter(annotation))
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return _build_input(annotation)
    if annotation is uuid.UUID:
        return uuid.uuid4()
    if annotation is datetime:
        return datetime(2026, 7, 1, 8, 0, tzinfo=UTC)
    if annotation is date:
        return date(2026, 7, 1)
    if annotation is bool:
        return True
    if annotation is int:
        return 1
    if annotation is float:
        return 1.0
    if annotation is bytes:
        return b"test"
    if annotation is str:
        if "period_month" in field_name:
            return "2026-07"
        if "email" in field_name:
            return "tester@example.com"
        if "url" in field_name:
            return "https://example.com/test"
        return f"test-{field_name.replace('_', '-')}"
    return "test-value"


def _build_input(model: type[BaseModel]) -> BaseModel:
    values: dict[Any, Any] = {}
    for name, field in model.model_fields.items():
        if field.is_required():
            values[name] = _required_value(field.annotation, name)
    return model.model_construct(**values)


def _context() -> SimpleNamespace:
    return SimpleNamespace(
        db=object(),
        session_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        user=SimpleNamespace(id=uuid.uuid4(), name="测试用户"),
        reason="coverage adapter contract",
        raw_request=SimpleNamespace(trace_id=uuid.uuid4()),
    )


def _specs(prefix: str, excluded: set[str] | None = None) -> list[Any]:
    excluded = excluded or set()
    return [
        spec
        for spec in tool_registry.list()
        if spec.name.startswith(f"{prefix}.") and spec.name not in excluded
    ]


@pytest.mark.anyio
async def test_quality_agent_tool_adapters_forward_validated_inputs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tuple_sizes = {
        "get_products": 2,
        "get_batches": 2,
        "get_batches_wide": 2,
        "list_resource_records": 2,
        "list_oos_oot_records": 2,
    }
    capa_double = _ServiceDouble()
    monkeypatch.setattr(quality_tools, "quality_capa", capa_double)
    doubles: list[_ServiceDouble] = [capa_double]
    for dependency_name in (
        "agent_queries",
        "change_action_plan",
        "cpv_batch",
        "cpv_parameter",
        "cpv_product",
        "cpv_statistics",
        "deviation_workbench",
        "external_quality",
        "feishu_capa",
        "historical_deviation",
        "inspection",
        "inspection_feishu_crud",
        "inspection_items_mirror",
        "oos_oot",
        "quality_deviation",
        "quality_feishu_pages",
        "quality_feishu_pages_oos_oot",
        "quality_feishu_sync",
        "quality_change",
        "quality_statistics",
        "validation",
    ):
        double = _ServiceDouble(tuple_sizes=tuple_sizes)
        doubles.append(double)
        monkeypatch.setattr(quality_tools, dependency_name, double)

    # These adapters validate a returned ORM row against a detailed response
    # schema. They are covered by their existing focused integration tests.
    excluded = {
        "quality.create_cpv_parameter",
        "quality.create_cpv_product",
        "quality.get_cpv_product",
        "quality.get_inspection_record",
        "quality.get_oos_oot_record",
        "quality.update_cpv_parameter",
        "quality.update_cpv_product",
    }

    invoked: list[str] = []
    for spec in _specs("quality", excluded):
        result = await spec.handler(_context(), _build_input(spec.input_model))
        assert result is not None
        invoked.append(spec.name)

    # 退休 5 个飞书 CAPA 台账/同步工具后（#109 台账本地化收尾），实际为 63 个。
    assert len(invoked) >= 60
    assert sum(len(double.calls) for double in doubles) >= len(invoked)
    assert len(capa_double.calls) == 11


@pytest.mark.anyio
async def test_warehouse_agent_tool_adapters_cover_inventory_and_feishu_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    double = _ServiceDouble()
    find_raw_materials = AsyncMock(return_value=[])
    monkeypatch.setattr(double, "find_raw_materials", find_raw_materials)
    monkeypatch.setattr(warehouse_tools, "_warehouse_service", lambda _context: double)
    ai_double = _ServiceDouble()
    monkeypatch.setattr(warehouse_tools, "WarehouseAIService", lambda _db: ai_double)
    monkeypatch.setattr(
        warehouse_ws_client,
        "get_ws_status",
        AsyncMock(return_value=_EmptyResult()),
    )
    monkeypatch.setattr(
        warehouse_ws_client,
        "restart_ws_from_db",
        AsyncMock(return_value=_EmptyResult()),
    )

    invoked: list[Any] = []
    for spec in _specs("warehouse"):
        if spec.write:
            continue
        data = _build_input(spec.input_model)
        if spec.name == "warehouse.get_raw_material_stock":
            data = spec.input_model.model_validate({"code": "MATERIAL-A01"})
        elif spec.name == "warehouse.list_page_records":
            data = spec.input_model.model_validate({"page_key": "raw-detail"})
        result = await spec.handler(_context(), data)
        assert result is not None
        invoked.append(spec.name)

    assert set(invoked) == {
        "warehouse.get_raw_material_stock",
        "warehouse.list_raw_materials",
        "warehouse.list_packaging_materials",
        "warehouse.list_products",
        "warehouse.list_page_records",
        "warehouse.get_inventory_summary",
        "warehouse.get_trend_summary",
        "warehouse.get_hardware_cost_summary",
    }
    find_raw_materials.assert_awaited_once_with("MATERIAL-A01", limit=21)
    assert len(double.calls) == 4
    assert {name for name, _, _ in ai_double.calls} == {
        "get_inventory_summary",
        "get_trend_anomaly_summary",
        "get_hardware_cost_summary",
    }


@pytest.mark.anyio
async def test_procurement_read_agent_tool_adapters_cover_all_list_shapes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = SimpleNamespace(
        id=uuid.uuid4(),
        request_department="办公部门",
        total_amount=100,
        status=procurement_tools.PurchaseRequestStatus.rejected,
        request_date=date(2026, 11, 30),
        items=[],
    )
    office_review = AsyncMock(return_value=SimpleNamespace(
        source=source, rejection="请核对数量", new_total=100, changes=[],
    ))
    mocks = {
        "review_office_revision": office_review,
        "list_invoice_recognition_records": AsyncMock(return_value=([], 0)),
        "list_suppliers": AsyncMock(return_value=([], 0, [])),
        "list_purchase_requests": AsyncMock(return_value=([], 0)),
        "list_purchase_order_lines": AsyncMock(return_value=([], 0)),
        "get_purchase_request": AsyncMock(return_value={}),
        "export_purchase_order_lines_xlsx": AsyncMock(return_value=b"xlsx"),
        "list_material_catalog": AsyncMock(return_value=([], 0, None)),
        "list_contract_records": AsyncMock(return_value=([], 0)),
    }
    for name, mock in mocks.items():
        monkeypatch.setattr(procurement_tools, name, mock)

    excluded = {
        "procurement.get_purchase_request",
        "procurement.get_contract_template",
        "procurement.get_replenishment_basis",
    }
    invoked: list[Any] = []
    for spec in _specs("procurement", excluded):
        if spec.write:
            continue
        result = await spec.handler(_context(), _build_input(spec.input_model))
        assert result is not None
        if spec.name == "procurement.list_approval_queue":
            assert result == {
                "data": [], "meta": {"page": 1, "page_size": 20, "total": 0},
            }
        if spec.name == "procurement.review_rejected_office_purchase":
            assert result["display_arguments"]["驳回意见"] == "请核对数量"
            assert result["confirmation_arguments"] is None
        invoked.append(spec.name)

    office_review.assert_awaited_once()
    assert set(invoked) == {
        "procurement.export_purchase_orders",
        "procurement.list_approval_queue",
        "procurement.list_contract_records",
        "procurement.list_contract_templates",
        "procurement.list_invoice_records",
        "procurement.list_material_catalog",
        "procurement.list_purchase_orders",
        "procurement.list_purchase_requests",
        "procurement.list_suppliers",
        "procurement.review_rejected_office_purchase",
    }
    assert any(mock.await_count for mock in mocks.values())
