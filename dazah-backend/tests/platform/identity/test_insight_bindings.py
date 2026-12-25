from app.platform.identity.page_policy import api_binding_for_route, page_key_for_route


def test_fa_insights_are_not_authorized_by_a_generic_production_page() -> None:
    assert page_key_for_route("/production/insights") == "production:insights"
    for method, suffix, level, action in (
        ("GET", "", "query", None),
        ("GET", "/dialogues", "query", None),
        ("GET", "/dialogues/{thread_id}", "query", None),
        ("POST", "/dialogues/ask", "operate", None),
        ("PATCH", "/dialogues/{thread_id}", "operate", None),
        ("DELETE", "/dialogues/{thread_id}", "operate", "delete"),
        ("POST", "/dialogues/{thread_id}/review", "operate", None),
        ("GET", "/dialogues/{thread_id}/export", "operate", "sensitive_export"),
        ("POST", "/analyze", "operate", None),
        ("POST", "/review", "operate", None),
        ("POST", "/approve", "operate", "approve"),
        ("GET", "/export", "operate", "sensitive_export"),
    ):
        binding = api_binding_for_route(
            method, "/api/v1/production/insights/{workshop}/{product}" + suffix
        )
        assert binding is not None
        assert tuple(binding.page_keys) == ("production:insights",)
        assert binding.permission == level
        assert binding.sensitive_action == action
