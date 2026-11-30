"""Page permission registration for the hardware plan stock check page."""

import json
from pathlib import Path

from app.platform.identity.page_policy import (
    PAGES_BY_KEY,
    api_binding_for_route,
    page_key_for_route,
)

LIFECYCLE_PATH = (
    Path(__file__).resolve().parents[3]
    / "app"
    / "platform"
    / "identity"
    / "page_permission_lifecycle.json"
)


def test_hardware_plan_page_is_registered_with_all_scope() -> None:
    page = PAGES_BY_KEY.get("purchasing:hardware-plan")
    assert page is not None
    assert page.module_code == "procurement"
    assert page.route_path == "/purchasing/hardware-plan"
    assert page.page_name == "五金计划库存核对"
    # 库存数据没有部门归属，页面只支持全部数据范围。
    assert tuple(page.supported_scope_types) == ("all",)
    assert page_key_for_route("/purchasing/hardware-plan") == "purchasing:hardware-plan"


def test_hardware_plan_api_bindings_require_query_permission() -> None:
    # 核对与结果下载都是只读分析，不写库，查询权限即可，也不挂任何敏感动作。
    for route_path in (
        "/api/v1/procurement/hardware-plan/check",
        "/api/v1/procurement/hardware-plan/result",
    ):
        binding = api_binding_for_route("POST", route_path)
        assert binding is not None, route_path
        assert binding.page_keys == ("purchasing:hardware-plan",)
        assert binding.permission == "query"
        assert binding.sensitive_action is None


def test_hardware_plan_page_has_active_lifecycle_entry() -> None:
    ledger = json.loads(LIFECYCLE_PATH.read_text(encoding="utf-8"))
    entry = ledger["pages"]["purchasing:hardware-plan"]
    assert entry == {
        "status": "active",
        "module_code": "procurement",
        "route_path": "/purchasing/hardware-plan",
        "actions": {},
    }
