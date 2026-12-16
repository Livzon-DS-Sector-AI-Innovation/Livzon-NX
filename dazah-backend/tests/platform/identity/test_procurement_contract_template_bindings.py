"""采购合同模板接口必须登记到采购设置和合同生成页面。"""

from app.platform.identity.page_policy import PAGE_API_BINDINGS


def _bindings(method: str, path: str):
    return [
        binding
        for binding in PAGE_API_BINDINGS
        if binding.method == method and binding.route_path == path
    ]


def test_contract_template_routes_are_bound_to_purchasing_pages() -> None:
    settings = _bindings("GET", "/api/v1/procurement/contract-templates")
    upload = _bindings("POST", "/api/v1/procurement/contract-templates/{category}")
    layout = _bindings(
        "GET", "/api/v1/procurement/contract-templates/{category}/layout"
    )
    recall = _bindings("POST", "/api/v1/procurement/contracts/group-message/recall")
    assert settings and upload and layout and recall
    assert all("purchasing:settings" in item.page_keys for item in settings + upload)
    assert all(item.permission == "query" for item in settings + layout)
    assert all(item.permission == "operate" for item in upload + recall)
    assert any(
        key.startswith("purchasing:contract-generation:")
        for item in layout + recall
        for key in item.page_keys
    )
