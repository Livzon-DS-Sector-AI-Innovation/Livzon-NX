"""排产异常与待处理事项 API 的页面权限绑定验收。

读接口登记为 query；登记 / 修改 / 作废 / 忽略 / 恢复 / 标记 / 撤销要求 operate。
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
    """登记、修改、作废、忽略、恢复、标记、撤销都要求 operate；读取与导出只要 query。"""
    for (method, path), bindings in _bindings().items():
        for binding in bindings:
            write = method == "POST" or method == "PATCH"
            expected = "operate" if write else "query"
            assert binding.permission == expected, (
                f"{method} {path} 权限应为 {expected}"
            )
            assert set(binding.page_keys) == {
                "production:anomalies",
                "production:overview",
            }, f"{method} {path} 页面绑定不符: {sorted(binding.page_keys)}"
