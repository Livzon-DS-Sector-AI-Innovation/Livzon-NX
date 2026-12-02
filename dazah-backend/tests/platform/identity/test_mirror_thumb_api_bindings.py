"""镜像附件缩略图端点的页面绑定登记守护测试。

新路径模板必须在 page_policy 注册，否则 get_current_user 不设置
current_page_key，缩略图请求将 403「页面上下文不一致」。
"""

from app.platform.identity.page_policy import api_binding_for_route

ADMIN_THUMB_PATH = (
    "/api/v1/administration/page-data/{page_key}/{binding_id}/record/{record_id}"
    "/attachments/{field_id}/{file_token}/thumb"
)
WAREHOUSE_THUMB_PATH = (
    "/api/v1/warehouse/page-data/{page_key}/{binding_id}/record/{record_id}"
    "/attachments/{field_id}/{file_token}/thumb"
)


def test_admin_thumb_route_binds_mirror_pages():
    binding = api_binding_for_route("GET", ADMIN_THUMB_PATH)
    assert binding is not None
    assert "admin:scrap-materials" in binding.page_keys
    assert "admin:seals" in binding.page_keys


def test_warehouse_thumb_route_is_bound():
    binding = api_binding_for_route("GET", WAREHOUSE_THUMB_PATH)
    assert binding is not None
    assert len(binding.page_keys) > 0


def test_thumb_routes_require_query_permission_only():
    for path in (ADMIN_THUMB_PATH, WAREHOUSE_THUMB_PATH):
        binding = api_binding_for_route("GET", path)
        assert binding is not None
        assert binding.permission == "query"
