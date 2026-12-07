import pytest

from app.platform.identity.page_policy import api_binding_for_route, get_page_definition


@pytest.mark.parametrize(
    "module", ["quality", "equipment", "safety", "registration", "hr"]
)
def test_retired_todo_route_has_no_permission_binding(module: str) -> None:
    assert api_binding_for_route("GET", f"/api/v1/{module}/my-todos") is None


@pytest.mark.parametrize(
    "key",
    [
        "equipment:maintenance",
        "safety:risk-hazard:hazard-inspection:hazard-inspection-ledger",
        "safety:emergency-accident:accident-ledger",
        "safety:training-check:safety-check",
    ],
)
def test_existing_business_pages_keep_their_grant_scope_options(key: str) -> None:
    definition = get_page_definition(key)

    assert definition is not None
    assert definition.supported_scope_types == (
        "not_applicable",
        "department_tree",
        "departments",
        "all",
    )
