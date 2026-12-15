from app.platform.identity.page_policy import api_binding_for_route, page_key_for_route


def test_report_requires_history_page_and_respective_actions() -> None:
    assert page_key_for_route("/production/daily-report") == "production:anomalies"
    for method, suffix, permission, sensitive in (
        ("GET", "", "query", None),
        ("POST", "/archive", "operate", None),
        ("GET", "/export", "operate", "sensitive_export"),
    ):
        binding = api_binding_for_route(
            method, "/api/v1/production/daily-reports" + suffix
        )
        assert binding is not None
        assert tuple(binding.page_keys) == ("production:anomalies",)
        assert binding.permission == permission
        assert binding.sensitive_action == sensitive
        assert binding.scope_adapter == "production.plan"
