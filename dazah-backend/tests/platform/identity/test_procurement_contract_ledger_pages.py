"""采购合同台账接口挂在采购设置和合同汇总页面上。"""

from app.platform.identity.page_policy import PAGE_API_BINDINGS


def test_contract_ledger_pages_split_settings_and_summary() -> None:
    bindings = {(item.method, item.route_path): item for item in PAGE_API_BINDINGS}
    listing = bindings[("GET", "/api/v1/procurement/contract-ledger")]
    assert listing.page_keys == ("purchasing:contract-summary",)
    deleting = bindings[("DELETE", "/api/v1/procurement/contract-ledger/{row_id}")]
    assert deleting.page_keys == ("purchasing:contract-summary",)
    assert deleting.sensitive_action == "delete"
    saving = bindings[("PUT", "/api/v1/procurement/contract-ledger-config")]
    assert saving.page_keys == ("purchasing:settings",)
    generated = bindings[("GET", "/api/v1/procurement/contracts")]
    assert generated.scope_adapter == "procurement.contract_category"
