"""液体过磅通知设置接口必须登记在仓储设置页。"""

from app.platform.identity.page_policy import api_binding_for_route


def test_liquid_weigh_notify_settings_routes_are_bound() -> None:
    get_binding = api_binding_for_route(
        "GET", "/api/v1/warehouse/liquid-weigh-notify-settings"
    )
    put_binding = api_binding_for_route(
        "PUT", "/api/v1/warehouse/liquid-weigh-notify-settings"
    )
    contacts = api_binding_for_route(
        "GET", "/api/v1/warehouse/liquid-weigh-notify-contacts"
    )
    assert get_binding is not None
    assert put_binding is not None
    assert contacts is not None
    assert get_binding.permission == "query"
    assert put_binding.permission == "operate"
    assert contacts.permission == "query"
    assert set(get_binding.page_keys) == {"warehouse:warehouse-settings"}
    assert set(put_binding.page_keys) == {"warehouse:warehouse-settings"}
    assert set(contacts.page_keys) == {"warehouse:warehouse-settings"}
