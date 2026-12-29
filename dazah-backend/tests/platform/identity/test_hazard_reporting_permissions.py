from unittest.mock import AsyncMock
from uuid import uuid4

from app.platform.identity import page_policy
from app.platform.identity.public_api import BoundEmployee, bound_employee_options

PAGE = "safety:risk-hazard:hazard-inspection:hazard-reporting"


def test_reporting_page_and_actions_are_scoped():
    page = page_policy.get_page_definition(PAGE)
    assert page and page.route_path == "/safety/hazard-reporting"
    assert "departments" in page.supported_scope_types
    routes = [
        b for b in page_policy.api_bindings_for_module("safety") if PAGE in b.page_keys
    ]
    assert len(routes) == 8
    for route in routes:
        assert (
            page_policy.api_binding_for_route(route.method, route.route_path) == route
        )
        assert route.scope_adapter == "safety.department"
        sensitive = route.route_path.endswith(
            ("/config", "/retry", "/directory", "/directory/sync")
        )
        assert route.sensitive_action == ("sync_config" if sensitive else None)
        assert route.permission == ("operate" if sensitive else "query")


async def test_options_are_bound_and_matching_both_ids():
    db = AsyncMock()
    uid = uuid4()
    db.execute.return_value = [(uid, "测试", "测试部门", "E01", "测试岗位")]
    result = await bound_employee_options(db, user_id="user", union_id="union")
    assert result == [BoundEmployee(uid, "测试", "测试部门", "E01", "测试岗位")]
    sql = str(db.execute.await_args.args[0])
    assert (
        "feishu_union_id =" in sql and "feishu_user_id =" in sql and " OR " not in sql
    )
    assert "status =" in sql and "is_deleted IS false" in sql
    assert ".position" in sql
    db.execute.return_value = [(uid, "测试", None, "E01", None)]
    assert await bound_employee_options(db) == [BoundEmployee(uid, "测试", "", "E01")]
