import pytest

from app.modules.agent.runtime_experience import query_tool
from app.modules.agent.tool_policy import tool_exclusion_reason
from app.modules.agent.tool_registration import ensure_agent_tools_registered
from app.platform.identity.page_policy import api_binding_for_route, get_page_definition


@pytest.mark.parametrize(
    ("operation", "page_key", "result_kind"),
    [
        (
            "safety.list_hazards",
            "safety:risk-hazard:hazard-inspection:hazard-inspection-ledger",
            "records",
        ),
        (
            "safety.get_hazard",
            "safety:risk-hazard:hazard-inspection:hazard-inspection-ledger",
            "records",
        ),
        (
            "safety.get_hazard_stats",
            "safety:risk-hazard:hazard-inspection:hazard-inspection-ledger",
            "statistics",
        ),
        ("administration.list_notices", "admin:notice", "records"),
        ("administration.get_notice", "admin:notice", "records"),
        ("administration.get_dormitory_stats", "admin:dormitory", "statistics"),
        ("equipment.list_assets", "equipment:assets", "records"),
        ("equipment.get_inspection_progress", "equipment:inspection", "statistics"),
        ("safety.list_checks", "safety:training-check:safety-check", "records"),
        ("safety.list_work_permit_status", "safety:ops-safety:work-permits", "records"),
    ],
)
def test_safety_and_administration_are_discoverable_as_scoped_reads(
    operation: str, page_key: str, result_kind: str
) -> None:
    ensure_agent_tools_registered()
    spec = query_tool(operation)
    page = get_page_definition(page_key)

    assert spec is not None and page is not None
    assert spec.module == page.module_code == operation.partition(".")[0]
    assert spec.page_keys == (page_key,)
    assert spec.permission_key == "module.agent.read"
    assert spec.method == "GET"
    binding = api_binding_for_route(spec.method, f"/api/v1{spec.path}")
    assert binding is not None and page_key in binding.page_keys
    assert binding.permission == "query"
    assert spec.input_schema["additionalProperties"] is False
    assert spec.output_schema["properties"]
    assert spec.result_kind == result_kind
    assert not spec.write and not spec.confirmation_required
    assert not spec.human_decision_required


def test_platform_admin_routes_still_cannot_be_registered() -> None:
    assert (
        tool_exclusion_reason(
            name="administration.list_platform_users",
            path="/admin/users",
            page_keys=("admin:notice",),
            module="administration",
        )
        == "身份与组织管理不接入 Livzon"
    )
