import pytest

from app.platform.identity.page_policy import api_binding_for_route, page_key_for_route


@pytest.mark.parametrize(
    ("page", "method", "path", "permission", "action"),
    [
        ("/hr/profile", "GET", "/departments", "query", None),
        ("/hr/employee-fill", "GET", "/onboarding/names", "query", None),
        ("/hr/offboarding", "GET", "/employees", "query", None),
        ("/hr/recruitment", "POST", "/onboarding/from-interview", "operate", None),
        ("/hr/position-transfer", "GET", "/hr-settings/feishu-members", "query", None),
        ("/hr/settings/approval", "GET", "/hr-settings/feishu-members", "query", None),
        (
            "/hr/settings/dept-scopes",
            "GET",
            "/hr-settings/feishu-members",
            "query",
            None,
        ),
        ("/hr/settings/feishu", "PUT", "/email/config", "operate", "sync_config"),
        ("/hr/settings/feishu", "POST", "/email/config/test", "operate", None),
        (
            "/hr/settings/feishu",
            "POST",
            "/email/upload-offer-template",
            "operate",
            None,
        ),
        ("/hr/settings/reminder/example", "GET", "/departments/tree", "query", None),
        (
            "/hr/settings/reminder/example",
            "GET",
            "/dept-approval-configs/names",
            "query",
            None,
        ),
        (
            "/hr/settings/reminder/example",
            "GET",
            "/hr-settings/hr-members",
            "query",
            None,
        ),
        (
            "/hr/training/sign-in",
            "PUT",
            "/training-ledgers/{record_id}",
            "operate",
            None,
        ),
        (
            "/hr/training/ledger",
            "GET",
            "/training-sessions/{session_id}",
            "query",
            None,
        ),
        (
            "/hr/training/ledger",
            "GET",
            "/training-sessions/{session_id}/documents",
            "operate",
            "sensitive_export",
        ),
        (
            "/hr/training/ledger",
            "POST",
            "/training-sessions/from-ledger",
            "operate",
            None,
        ),
        (
            "/hr/training/ledger",
            "POST",
            "/training-oral-exam/export",
            "operate",
            "sensitive_export",
        ),
        (
            "/hr/training/ledger",
            "POST",
            "/training-practical-exam/export",
            "operate",
            "sensitive_export",
        ),
    ],
)
def test_hr_shared_endpoints_accept_their_business_page(
    page: str, method: str, path: str, permission: str, action: str | None
) -> None:
    binding = api_binding_for_route(method, f"/api/v1/hr{path}")
    assert binding is not None
    assert page_key_for_route(page) in binding.page_keys
    assert binding.permission == permission
    assert binding.sensitive_action == action


def test_shared_reads_do_not_grant_other_actions() -> None:
    employee_detail = api_binding_for_route("GET", "/api/v1/hr/employees/{employee_id}")
    department_org_tree = api_binding_for_route(
        "GET", "/api/v1/hr/departments/org-tree"
    )
    approval_configs = api_binding_for_route("GET", "/api/v1/hr/dept-approval-configs")
    member_sync = api_binding_for_route(
        "POST", "/api/v1/hr/hr-settings/hr-members/sync"
    )

    assert employee_detail is not None
    assert "hr:offboarding" not in employee_detail.page_keys
    for binding in (department_org_tree, approval_configs, member_sync):
        assert binding is not None
        assert "hr:hr-settings:hr-settings-reminder" not in binding.page_keys
