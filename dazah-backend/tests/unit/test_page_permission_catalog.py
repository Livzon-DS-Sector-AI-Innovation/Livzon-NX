from dataclasses import replace

import pytest
from fastapi import FastAPI

from app.platform.identity import page_policy
from app.platform.identity.menu_seed_data import SEED_MENUS
from app.platform.identity.page_route_catalog import load_frontend_page_routes


def test_procurement_catalog_covers_actual_endpoints_and_valid_menu_pages():
    assert page_policy.page_api_catalog_gaps("procurement") == []


def test_requested_module_catalogs_cover_all_live_api_routes():
    from app.main import app

    page_policy.register_api_catalog_provider(
        lambda: page_policy.collect_http_route_catalog(app.routes)
    )
    routes = load_frontend_page_routes()
    for module_code in page_policy.PAGES_BY_MODULE:
        issues = page_policy.frontend_page_catalog_issues(module_code, routes)
        assert issues.messages() == []
        assert page_policy.page_api_catalog_gaps(module_code) == []


@pytest.mark.parametrize(
    ("path", "action"),
    [
        ("environment/monitoring/backfill", "sync_config"),
        ("safety/work-permits/mirror-sync", "sync_config"),
        ("safety/fire-equipment/writeback-table/init", "sync_config"),
        ("safety/fire-equipment/sync", "sync_config"),
        ("safety/safety-target-agreements/import", "bulk_import"),
        ("safety/safety-duty-assessments/import", "bulk_import"),
        ("safety/work-certificates/import", "bulk_import"),
        ("safety/guardian-roster/import", "bulk_import"),
        ("safety/emergency-plans/{plan_id}/ai/import", "bulk_import"),
        ("safety/safety-commitments/{report_id}/publish", "publish"),
        ("warehouse/analysis/profiles", "publish"),
        (
            "warehouse/analysis/profiles/{profile_id}/prompts/{prompt_id}/publish",
            "publish",
        ),
    ],
)
def test_operations_require_declared_page_action(path: str, action: str) -> None:
    binding = page_policy.api_binding_for_route("POST", f"/api/v1/{path}")
    assert binding is not None
    assert binding.permission == "operate"
    assert binding.sensitive_action == action
    for key in binding.page_keys:
        assert action in {
            a.key for a in page_policy.PAGES_BY_KEY[key].sensitive_actions
        }


def test_research_placeholders_do_not_hide_unreviewed_frontend_routes():
    routes = ("/rd/projects", "/rd/pilot-workflow/[id]", "/rd/pilot-workflow/new")
    assert page_policy.frontend_page_catalog_issues("research", routes).messages() == []
    assert page_policy.frontend_page_catalog_issues(
        "research", ("/rd/experimental-unregistered",)
    ).messages()


def test_hazard_ledger_list_and_detail_resolve_to_the_same_independent_grant():
    ledger = "safety:risk-hazard:risk-grading:hazard-ledger"
    assert (
        page_policy.page_key_for_route("/safety/hazard-identification/ledger") == ledger
    )
    assert (
        page_policy.page_key_for_route("/safety/hazard-identification/ledger/example")
        == ledger
    )


def test_position_training_import_requires_bulk_import_action():
    binding = page_policy.api_binding_for_route(
        "POST", "/api/v1/hr/position-training-lists/import"
    )
    assert binding is not None
    assert binding.permission == "operate"
    assert binding.sensitive_action == "bulk_import"


def test_production_workshop_exports_are_independent_actions():
    for page in page_policy.PAGES_BY_MODULE["production"]:
        if page.page_key.startswith("production:batches:workshop-"):
            assert "sensitive_export" in {
                action.key for action in page.sensitive_actions
            }


def test_every_non_export_action_has_an_enforcement_point():
    # Local file downloads are verified by the Next server action against /me.
    # These two conditional writes have additional checks in their handlers.
    guarded = {
        ("production:plan:scheduling", "schedule-archive"),
        *((key, "sync_config") for key in page_policy.WAREHOUSE_MATERIAL_PAGE_ALIASES),
    }
    for binding in page_policy.PAGE_API_BINDINGS:
        actions = set()
        if binding.sensitive_action:
            actions.add(binding.sensitive_action)
        selector = binding.action_selector
        if isinstance(selector, page_policy.EnumActionSelector):
            actions.update(action for _, action in selector.actions)
        elif selector:
            actions.update((selector.when_true, selector.when_false))
        for page_key in binding.page_keys:
            guarded.update((page_key, action) for action in actions)
    declared = {
        (page.page_key, action.key)
        for page in page_policy.PAGES_BY_KEY.values()
        for action in page.sensitive_actions
        if action.key != "sensitive_export"
    }
    assert not declared - guarded


def test_production_catalog_tracks_current_workshop_and_operation_pages():
    expected = {
        "production:overview",
        "production:insights",
        "production:batches:workshop-101-1",
        "production:batches:workshop-101-2",
        "production:batches:workshop-102-1",
        "production:batches:workshop-102-2",
        "production:batches:workshop-103:ws103-phenylalanine",
        "production:batches:workshop-103:ws103-lovastatin",
        "production:batches:workshop-201-1",
        "production:batches:workshop-201-2",
        "production:batches:workshop-201-3",
        "production:batches:workshop-202",
        "production:batches:workshop-203",
        "production:batches:workshop-203-3",
        "production:plan:sales-plan",
        "production:plan:scheduling",
        "production:plan:auto-scheduling",
        "production:anomalies",
        "production:shift-log:shift-log-deviation",
        "production:shift-log:shift-log-quality",
        "production:shift-log:shift-log-summary",
        "production:shift-log:shift-log-handover",
        "production:label-verification",
        "production:pressure",
    }
    assert {
        page.page_key for page in page_policy.PAGES_BY_MODULE["production"]
    } == expected


@pytest.mark.parametrize(
    "route",
    (
        "/production/process",
        "/production/process/parameters",
        "/production/records",
        "/production/balance",
    ),
)
def test_removed_production_routes_have_no_page_identity(route: str) -> None:
    assert page_policy.page_key_for_route(route) is None


def test_removed_production_menus_are_not_seeded() -> None:
    production = next(menu for menu in SEED_MENUS if menu["key"] == "production")
    child_keys = {child["key"] for child in production["children"] or []}
    assert child_keys.isdisjoint({"process", "records", "balance"})


def test_new_endpoint_without_a_page_contract_blocks_publication(monkeypatch):
    monkeypatch.setattr(
        page_policy,
        "_api_catalog_provider",
        lambda: [("POST", "/api/v1/procurement/unregistered")],
    )
    assert any(
        "POST /api/v1/procurement/unregistered" in gap
        for gap in page_policy.page_api_catalog_gaps("procurement")
    )


def test_frontend_catalog_contains_new_categories_but_not_directory_grants():
    assert (
        page_policy.page_key_for_route("/purchasing/request/urgent")
        in page_policy.PAGES_BY_KEY
    )
    assert (
        page_policy.page_key_for_route("/purchasing/settings")
        in page_policy.PAGES_BY_KEY
    )
    assert "purchasing" not in page_policy.PAGES_BY_KEY
    assert "hr" not in page_policy.PAGES_BY_KEY


def test_real_catalog_includes_hidden_duplicate_and_mounted_http_routes():
    app = FastAPI()
    app.add_api_route("/api/v1/hr/hidden", lambda: None, include_in_schema=False)
    app.add_api_route("/api/v1/hr/hidden", lambda: None, include_in_schema=False)
    child = FastAPI()
    child.add_api_route("/events", lambda: None, methods=["POST"])
    app.mount("/api/v1/hr/sub", child)
    actual = page_policy.collect_http_route_catalog(app.routes)
    assert actual.count(("GET", "/api/v1/hr/hidden")) == 2
    assert ("POST", "/api/v1/hr/sub/events") in actual


def test_main_catalog_does_not_depend_on_cached_openapi(monkeypatch):
    from app import main

    app = FastAPI()
    app.openapi()
    app.add_api_route("/api/v1/hr/hidden", lambda: None, include_in_schema=False)
    monkeypatch.setattr(main, "app", app)
    assert ("GET", "/api/v1/hr/hidden") in main._page_permission_api_catalog()


@pytest.mark.parametrize(
    "patch",
    [
        {"permission": "unknown"},
        {"page_keys": ()},
        {"page_keys": ("hr:employee-management:profile",)},
        {"page_keys": ("purchasing:supplier", "purchasing:supplier")},
        {"scope_adapter": " "},
        {"sensitive_action": "bulk_import", "permission": "query"},
        {"method": "DELETE", "permission": "query", "sensitive_action": "delete"},
        {"method": "DELETE", "permission": "operate", "sensitive_action": None},
    ],
)
def test_invalid_binding_fails_at_lookup_and_publication(monkeypatch, patch):
    original = page_policy.PageApiBinding(
        route_path="/api/v1/procurement/suppliers/import",
        method="POST",
        page_keys=("purchasing:supplier",),
        permission="operate",
        sensitive_action="bulk_import",
        scope_adapter="not_applicable",
    )
    broken = replace(original, **patch)
    monkeypatch.setattr(page_policy, "PAGE_API_BINDINGS", (broken,))
    monkeypatch.setattr(
        page_policy,
        "_api_catalog_provider",
        lambda: [(broken.method, broken.route_path)],
    )
    assert page_policy.api_binding_for_route(broken.method, broken.route_path) is None
    assert any(
        "接口策略无效" in gap
        for gap in page_policy.page_api_catalog_gaps("procurement")
    )


def test_duplicate_actual_routes_and_orphaned_policy_block_publication(monkeypatch):
    binding = page_policy.PageApiBinding(
        route_path="/api/v1/hr/employees",
        method="GET",
        page_keys=("hr:employee-management:profile",),
        permission="query",
        scope_adapter="hr.employee_department",
    )
    monkeypatch.setattr(page_policy, "PAGE_API_BINDINGS", (binding,))
    monkeypatch.setattr(
        page_policy,
        "_api_catalog_provider",
        lambda: [
            ("GET", binding.route_path),
            ("GET", binding.route_path),
        ],
    )
    assert any("重复" in gap for gap in page_policy.page_api_catalog_gaps("hr"))
    monkeypatch.setattr(page_policy, "_api_catalog_provider", lambda: [])
    assert any("不存在" in gap for gap in page_policy.page_api_catalog_gaps("hr"))
