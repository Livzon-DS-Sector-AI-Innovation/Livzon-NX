from app.platform.identity.page_policy import api_binding_for_route


def test_sync_overview_access_is_query_only_and_module_scoped():
    for path, key in [
        ("equipment/inspection/feishu", "equipment:inspection"),
        ("equipment/repair", "equipment:maintenance"),
        ("production/feishu", "production:plan:scheduling"),
    ]:
        binding = api_binding_for_route("GET", f"/api/v1/{path}/sync-overview")
        assert binding and binding.permission == "query" and key in binding.page_keys
        assert binding.sensitive_action is None
        if path.startswith("equipment"):
            assert (
                binding.page_keys == (key,)
                and binding.scope_adapter == "equipment.workshop"
            )
        else:
            assert len(binding.page_keys) == 9
            assert all(page.startswith("production:") for page in binding.page_keys)
