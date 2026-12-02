"""五金计划库存核对并入物料价格计划查询页后的权限登记。"""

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


def test_hardware_plan_endpoints_are_bound_to_material_price_page() -> None:
    """并入物料价格计划查询页后，核对与结果下载接口改绑其页面键。"""
    for route_path in (
        "/api/v1/procurement/hardware-plan/check",
        "/api/v1/procurement/hardware-plan/result",
    ):
        binding = api_binding_for_route("POST", route_path)
        assert binding is not None, route_path
        assert binding.page_keys == ("purchasing:material-price",)
        # 只读分析、不写库，查询权限即可，也不挂任何敏感动作。
        assert binding.permission == "query"
        assert binding.sensitive_action is None


def test_hardware_plan_page_key_is_retired() -> None:
    page = PAGES_BY_KEY.get("purchasing:hardware-plan")
    assert page is None
    assert (
        page_key_for_route("/purchasing/hardware-plan")
        != "purchasing:hardware-plan"
    )


def test_retired_hardware_plan_lifecycle_entry_is_kept() -> None:
    ledger = json.loads(LIFECYCLE_PATH.read_text(encoding="utf-8"))
    entry = ledger["pages"]["purchasing:hardware-plan"]
    assert entry == {
        "status": "retired",
        "module_code": "procurement",
        "route_path": "/purchasing/hardware-plan",
        "actions": {},
    }
