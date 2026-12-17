"""排产异常与待处理事项 API 的页面权限绑定验收。

读接口登记为 query；登记 / 修改 / 作废 / 忽略 / 恢复 / 标记 / 撤销要求 operate；
两个导出接口与主线口径一致，要求 operate 外加 sensitive_export（导出单独授权）。
全部绑定到异常记录页和概览页。
"""

from app.platform.identity.page_policy import PAGE_API_BINDINGS

EXPECTED = {
    ("GET", "/api/v1/production/schedule-anomalies"),
    ("GET", "/api/v1/production/schedule-anomalies/export"),
    ("GET", "/api/v1/production/schedule-anomalies/daily"),
    ("GET", "/api/v1/production/schedule-anomalies/daily/export"),
    ("POST", "/api/v1/production/schedule-anomalies"),
    ("PATCH", "/api/v1/production/schedule-anomalies/{anomaly_id}"),
    ("POST", "/api/v1/production/schedule-anomalies/{anomaly_id}/void"),
    ("GET", "/api/v1/production/schedule-todos"),
    ("POST", "/api/v1/production/schedule-todos/notes/dismiss"),
    ("POST", "/api/v1/production/schedule-todos/notes/{note_key}/restore"),
    ("POST", "/api/v1/production/schedule-todos/changes/{change_id}/dismiss"),
    ("POST", "/api/v1/production/schedule-todos/changes/{change_id}/restore"),
}

EXPORT_ROUTES = {
    ("GET", "/api/v1/production/schedule-anomalies/export"),
    ("GET", "/api/v1/production/schedule-anomalies/daily/export"),
}


def _bindings() -> dict[tuple[str, str], list[object]]:
    found: dict[tuple[str, str], list[object]] = {}
    for binding in PAGE_API_BINDINGS:
        key = (binding.method, binding.route_path)
        if key in EXPECTED:
            found.setdefault(key, []).append(binding)
    return found


def test_anomaly_routes_are_registered() -> None:
    found = _bindings()
    missing = EXPECTED - set(found)
    assert not missing, f"未登记的排产异常端点: {sorted(missing)}"


def test_anomaly_write_bindings_require_operate() -> None:
    """登记、修改、作废、忽略、恢复、标记、撤销都要求 operate；读取只要 query。"""
    for (method, path), bindings in _bindings().items():
        if (method, path) in EXPORT_ROUTES:
            continue
        for binding in bindings:
            write = method == "POST" or method == "PATCH"
            expected = "operate" if write else "query"
            assert binding.permission == expected, (
                f"{method} {path} 权限应为 {expected}"
            )
            assert binding.sensitive_action is None, f"{method} {path} 不应挂敏感操作"


def test_anomaly_routes_bind_anomalies_and_overview_pages() -> None:
    for (method, path), bindings in _bindings().items():
        for binding in bindings:
            assert set(binding.page_keys) == {
                "production:anomalies",
                "production:overview",
            }, f"{method} {path} 页面绑定不符: {sorted(binding.page_keys)}"


def test_anomaly_exports_require_operate_and_sensitive_export() -> None:
    """导出是单独授权的敏感操作：有操作权限还不够，要另给导出权限。"""
    for key in EXPORT_ROUTES:
        bindings = _bindings()[key]
        assert bindings, f"未登记的导出端点: {key}"
        for binding in bindings:
            assert (binding.permission, binding.sensitive_action) == (
                "operate",
                "sensitive_export",
            ), f"{key[0]} {key[1]} 导出应为 operate + sensitive_export"
