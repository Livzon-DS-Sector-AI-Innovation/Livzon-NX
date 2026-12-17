from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace as _SimpleNamespace
from typing import Any, cast

import pytest

from app.modules.agent.schemas import AgentToolExecuteRequest, AgentTrustedSubject
from app.modules.agent.service import AgentService
from app.modules.agent.tool_registration import ensure_agent_tools_registered
from app.modules.agent.tools import tool_registry
from app.modules.quality import agent_tools as quality_agent_tools
from app.modules.quality.schemas.inspection import InspectionRecordOut

SimpleNamespace: Any = _SimpleNamespace


class AllowAllAccessScopeService:
    async def require_tool_access(self: Any, *args: Any, **kwargs: Any) -> Any:
        return None


EXPECTED_QUALITY_OPERATIONS = {
    "quality.list_finished_product_anomalies",
    "quality.list_qc_validations",
    "quality.list_documents",
    "quality.list_deviation_investigations",
    "quality.list_deviation_reports",
    "quality.list_deviation_workbench_reports",
    "quality.list_historical_deviations",
    "quality.list_lab_item_inbounds",
    "quality.list_lab_item_outbounds",
    "quality.list_oos_oot_reports",
    "quality.list_oos_oot_investigations",
    "quality.list_oot_ledger",
    "quality.list_oot_limit_products",
    "quality.list_product_departments",
    "quality.list_validation_reviews",
    "quality.add_capa_execution_track",
    "quality.auto_fill_capa_from_deviation",
    "quality.complete_capa_part",
    "quality.create_capa",
    "quality.create_change",
    "quality.create_change_action_plan",
    "quality.create_cpv_parameter",
    "quality.create_cpv_product",
    "quality.create_deviation",
    "quality.create_deviation_draft",
    "quality.create_validation",
    "quality.get_capa",
    "quality.get_capa_statistics",
    "quality.get_change",
    "quality.get_change_statistics",
    "quality.get_cpv_product",
    "quality.get_cpv_statistics",
    "quality.get_cpv_trend",
    "quality.get_deviation",
    "quality.get_deviation_statistics",
    "quality.get_feishu_capa_plan_track",
    "quality.get_feishu_validation",
    "quality.get_inspection_record",
    "quality.get_next_change_code",
    "quality.get_oos_oot_record",
    "quality.get_related_capas",
    "quality.get_validation",
    "quality.get_validation_statistics",
    "quality.link_capa_deviation",
    "quality.list_capa_departments",
    "quality.list_capas",
    "quality.list_change_action_plans",
    "quality.list_change_action_plans_by_change",
    "quality.list_changes",
    "quality.list_complaints",
    "quality.list_cpv_batches",
    "quality.list_cpv_cpp_batches",
    "quality.list_cpv_cqa_batches",
    "quality.list_cpv_parameters",
    "quality.list_cpv_products",
    "quality.list_deviation_report_records",
    "quality.list_department_confirmations",
    "quality.list_deviations",
    "quality.list_feishu_capa_plan_tracks",
    "quality.list_feishu_validations",
    "quality.list_inspection_records",
    "quality.list_lab_items",
    "quality.list_lab_instruments",
    "quality.list_finished_product_inspections",
    "quality.list_solid_material_inspections",
    "quality.list_liquid_material_inspections",
    "quality.list_oos_oot_records",
    "quality.list_product_quality_records",
    "quality.list_return_recalls",
    "quality.list_suppliers",
    "quality.list_validation_executions",
    "quality.list_validations",
    "quality.pull_feishu_validations",
    "quality.resubmit_capa",
    "quality.resubmit_deviation",
    "quality.run_change_action_plan_reminders",
    "quality.send_change_action_plan_reminder",
    "quality.submit_capa",
    "quality.submit_deviation",
    "quality.submit_deviation_investigation",
    "quality.sync_capa_plan_track_to_feishu",
    "quality.sync_change_action_plan",
    "quality.sync_change_action_plans_from_feishu",
    "quality.update_capa",
    "quality.update_change",
    "quality.update_change_action_plan",
    "quality.update_cpv_parameter",
    "quality.update_cpv_product",
    "quality.update_deviation",
    "quality.update_validation",
    "quality.update_validation_execution",
}


class FakeDb:
    async def get(self: Any, _model: Any, item_id: Any) -> Any:
        return SimpleNamespace(
            id=item_id,
            status="active",
            is_deleted=False,
            role="user",
            tenant_key="test",
        )


class FakeAgentRepository:
    def __init__(self: Any) -> None:
        self.tool_calls = []  # type: ignore[var-annotated]
        self.confirmations = []  # type: ignore[var-annotated]

    async def create_tool_call(
        self: Any,
        db: Any,
        *,
        session_id: Any,
        operation: Any,
        request_payload: Any,
    ) -> Any:
        call: Any = SimpleNamespace(
            session_id=session_id,
            operation=operation,
            request_payload=request_payload,
            status="started",
            response_payload=None,
            error_message=None,
        )
        self.tool_calls.append(call)
        return call

    async def finish_tool_call(
        self: Any,
        db: Any,
        call: Any,
        *,
        status: Any,
        response_payload: Any = None,
        error_message: Any = None,
    ) -> Any:
        call.status = status
        call.response_payload = response_payload
        call.error_message = error_message
        return call

    async def create_confirmation(
        self: Any,
        db: Any,
        *,
        session_id: Any,
        user_id: Any,
        operation: Any,
        summary: Any,
        risk_level: Any,
        request_payload: Any,
        expires_at: Any,
    ) -> Any:
        confirmation: Any = SimpleNamespace(
            id=uuid.uuid4(),
            session_id=session_id,
            user_id=user_id,
            operation=operation,
            summary=summary,
            risk_level=risk_level,
            request_payload=request_payload,
            result_payload=None,
            status="pending",
            expires_at=expires_at,
            executed_at=None,
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )
        self.confirmations.append(confirmation)
        return confirmation


def _quality_operation_names() -> set[str]:
    ensure_agent_tools_registered()
    return {
        tool.name for tool in tool_registry.list() if tool.name.startswith("quality.")
    }


def test_quality_agent_tools_are_registered() -> None:
    ensure_agent_tools_registered()
    editable = tool_registry.require(
        "quality.create_deviation_draft",
    ).runtime_editable
    assert set(editable) == {
        "title", "description", "department",
        "affected_items",
    }
    assert _quality_operation_names() == EXPECTED_QUALITY_OPERATIONS


def test_quality_tools_exclude_deleted_approval_and_config_operations() -> None:
    operations = _quality_operation_names()

    assert not any(".delete" in operation for operation in operations)
    assert "quality.approve_capa" not in operations
    assert "quality.reject_deviation" not in operations
    assert "quality.update_quality_feishu_app_settings" not in operations
    assert "quality.update_quality_feishu_entity_setting" not in operations
    assert tool_registry.get("quality.list_quality_sync_conflicts") is None
    assert tool_registry.get("quality.pull_quality_records_from_feishu") is None


@pytest.mark.anyio
async def test_quality_write_tool_returns_confirmation_before_execution() -> None:
    repo: Any = FakeAgentRepository()
    service = AgentService(
        settings=SimpleNamespace(AGENT_WRITE_CONFIRM_TTL_SECONDS=300),
        repo=repo,
        access_scope_service=AllowAllAccessScopeService(),
    )

    response = await service.execute_tool(
        cast(Any, FakeDb)(),
        request=AgentToolExecuteRequest(
            operation="quality.create_deviation",
            subject=AgentTrustedSubject(
                tenant_id="test",
                user_id=uuid.uuid4(),
                source="internal",
            ),
            body={
                "description": "洁净区压差异常",
                "affected_items": "产品A/批号B001",
            },
            reason="创建偏差记录",
        ),
    )

    assert response.ok is True
    assert response.requires_confirmation is True
    assert response.confirmation is not None
    assert response.confirmation.operation == "quality.create_deviation"
    assert repo.tool_calls[0].status == "confirmation_required"


def test_registered_quality_tools_preserve_workflow_contracts() -> None:
    ensure_agent_tools_registered()

    deviations = tool_registry.require("quality.list_deviations")
    assert deviations.workflow_allowed
    assert not deviations.write
    output_schema = deviations.output_schema
    assert output_schema["type"] == "object"
    assert set(output_schema["properties"]) == {"items", "total", "page", "page_size"}
    assert output_schema["properties"]["items"]["type"] == "array"
    create_deviation = tool_registry.require("quality.create_deviation")
    assert create_deviation.workflow_allowed
    assert create_deviation.write
    assert create_deviation.risk_level == "medium"
    for operation in {
        "quality.list_inspection_records",
        "quality.get_inspection_record",
        "quality.list_oos_oot_records",
        "quality.get_oos_oot_record",
        "quality.list_suppliers",
        "quality.list_complaints",
        "quality.list_return_recalls",
        "quality.list_product_quality_records",
    }:
        spec = tool_registry.require(operation)
        assert spec.workflow_allowed
        assert not spec.write


@pytest.mark.asyncio
async def test_list_inspection_records_tool_uses_quality_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record = InspectionRecordOut.model_construct(
        id=uuid.uuid4(),
        inspection_no="QC-001",
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )

    async def fake_list_resource_records(*args: Any, **kwargs: Any) -> Any:
        assert args[1] == "inspection_records"
        assert kwargs["filters"]["conclusion"] == "合格"
        return [record], 1

    monkeypatch.setattr(
        quality_agent_tools.inspection,  # type: ignore[attr-defined]
        "list_resource_records",
        fake_list_resource_records,
    )

    result = await quality_agent_tools.list_inspection_records(
        SimpleNamespace(db=cast(Any, FakeDb)()),
        quality_agent_tools.InspectionRecordListInput(conclusion="合格"),
    )

    assert result["total"] == 1
    assert result["items"][0]["inspection_no"] == "QC-001"


def test_quality_operations_are_available_from_backend_registry() -> None:
    assert _quality_operation_names()
