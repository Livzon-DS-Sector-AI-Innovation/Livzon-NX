"""菌种排产 API 的页面权限绑定验收：清单/生成两个端点必须登记到菌种车间页面。

勾选（PATCH）功能已按现场要求移除，对应绑定与端点一并下线。
"""


from app.platform.identity.page_policy import PAGE_API_BINDINGS

EXPECTED = {
    ("GET", "/api/v1/production/seed-culture-schedule"),
    ("POST", "/api/v1/production/seed-culture-schedule/generate"),
}


def _bindings() -> dict[tuple[str, str], list[object]]:
    found: dict[tuple[str, str], list[object]] = {}
    for binding in PAGE_API_BINDINGS:
        key = (binding.method, binding.route_path)
        if key in EXPECTED:
            found.setdefault(key, []).append(binding)
    return found


def test_seed_schedule_routes_are_registered() -> None:
    """清单/生成两个端点都完成页面权限登记。"""
    found = _bindings()
    missing = EXPECTED - set(found)
    assert not missing, f"未登记的菌种排产端点: {sorted(missing)}"


def test_seed_schedule_bindings_target_workshop_pages() -> None:
    """绑定挂到菌种车间页（workshop-101-1 等），生成要求 operate；无 PATCH 残留绑定。"""
    found = _bindings()
    for (method, path), bindings in found.items():
        page_keys = set()
        for binding in bindings:
            page_keys.update(binding.page_keys)
        assert any(
            key.startswith("production:batches:workshop-101-1") for key in page_keys
        ), f"{method} {path} 未挂到 101-1 菌种页: {sorted(page_keys)}"

    generate_key = ("POST", "/api/v1/production/seed-culture-schedule/generate")
    generate = [
        b for b in found[generate_key] if b.permission != "query"
    ]
    assert generate, "生成接口未要求 operate 权限"
    # 勾选功能已移除：不得残留 PATCH 绑定（否则目录校验会报"接口已不存在"）
    stale = [
        (b.method, b.route_path)
        for b in PAGE_API_BINDINGS
        if b.route_path.startswith("/api/v1/production/seed-culture-schedule")
        and b.method == "PATCH"
    ]
    assert not stale, f"残留的 PATCH 绑定: {stale}"
