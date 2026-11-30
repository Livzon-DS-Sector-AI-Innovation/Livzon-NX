"""菌种排产 API 的页面权限绑定验收：三个端点必须登记到菌种车间页面。"""


from app.platform.identity.page_policy import PAGE_API_BINDINGS

EXPECTED = {
    ("GET", "/api/v1/production/seed-culture-schedule"),
    ("POST", "/api/v1/production/seed-culture-schedule/generate"),
    ("PATCH", "/api/v1/production/seed-culture-schedule/{task_id}"),
}


def _bindings() -> dict[tuple[str, str], list[object]]:
    found: dict[tuple[str, str], list[object]] = {}
    for binding in PAGE_API_BINDINGS:
        key = (binding.method, binding.route_path)
        if key in EXPECTED:
            found.setdefault(key, []).append(binding)
    return found


def test_seed_schedule_routes_are_registered() -> None:
    """生成/清单/打勾三个端点都完成页面权限登记。"""
    found = _bindings()
    missing = EXPECTED - set(found)
    assert not missing, f"未登记的菌种排产端点: {sorted(missing)}"


def test_seed_schedule_bindings_target_workshop_pages() -> None:
    """绑定挂到菌种车间页（workshop-101-1 等），打勾/生成要求 operate。"""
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
    patch_key = (
        "PATCH",
        "/api/v1/production/seed-culture-schedule/{task_id}",
    )
    patch = [b for b in found[patch_key] if b.permission != "query"]
    assert patch, "打勾接口未要求 operate 权限"
