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


def test_price_history_import_endpoints_are_bound_to_settings_page() -> None:
    """历史价格导入是采购设置页的管理员写操作：operate 权限并挂审计。"""
    preview = api_binding_for_route(
        "POST", "/api/v1/procurement/material-prices/history-import/preview"
    )
    assert preview is not None
    assert preview.page_keys == ("purchasing:settings",)
    assert preview.permission == "operate"
    assert preview.sensitive_action is None

    import_binding = api_binding_for_route(
        "POST", "/api/v1/procurement/material-prices/history-import"
    )
    assert import_binding is not None
    assert import_binding.page_keys == ("purchasing:settings",)
    assert import_binding.permission == "operate"
    assert import_binding.sensitive_action == "sync_config"


def test_plan_review_endpoints_are_bound_to_material_price_page() -> None:
    """申购单预审只读分析：绑物料价格计划查询页 operate，不挂敏感动作。"""
    for route_path in (
        "/api/v1/procurement/material-prices/plan-review/preview",
        "/api/v1/procurement/material-prices/plan-review/download",
    ):
        binding = api_binding_for_route("POST", route_path)
        assert binding is not None, route_path
        assert binding.page_keys == ("purchasing:material-price",)
        assert binding.permission == "operate"
        assert binding.sensitive_action is None


def test_fill_review_combined_endpoint_is_bound_to_material_price_page() -> None:
    """补价+预审合并下载写文件：绑物料价格计划查询页 operate，不挂敏感动作。"""
    binding = api_binding_for_route(
        "POST", "/api/v1/procurement/material-prices/fill-review"
    )
    assert binding is not None
    assert binding.page_keys == ("purchasing:material-price",)
    assert binding.permission == "operate"
    assert binding.sensitive_action is None
