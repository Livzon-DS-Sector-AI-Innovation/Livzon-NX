from app.platform.identity.page_lifecycle import lifecycle_catalog_errors, load_ledger
from app.platform.identity.page_policy import (
    PAGE_DEFINITIONS,
    api_binding_for_route,
    get_page_definition,
    page_api_catalog_issues,
)


def test_historical_energy_pages_are_retired_and_cannot_be_granted() -> None:
    ledger = load_ledger()["pages"]
    for key in ("sources", "data", "sync-runs", "feishu-config"):
        page_key = f"energy:history:{key}"
        assert get_page_definition(page_key) is None
        assert ledger[page_key]["status"] == "retired"
        assert ledger[page_key]["route_path"] == f"/energy/{key}"
        assert all(
            action["status"] == "retired"
            for action in ledger[page_key]["actions"].values()
        )


def test_native_energy_has_reviewed_page_permissions_without_department_scopes() -> (
    None
):
    entry = api_binding_for_route("PUT", "/api/v1/energy/input-readings")
    assert entry is not None and entry.permission == "operate"
    assert entry.scope_adapter == "not_applicable"
    assert entry.page_keys == ("energy:reports",)
    settings = api_binding_for_route("PUT", "/api/v1/energy/bot-config")
    assert settings is not None and settings.page_keys == ("energy:settings",)
    report = get_page_definition("energy:reports")
    assert report is not None and "not_applicable" in report.supported_scope_types
    assert "departments" not in report.supported_scope_types
    pages = [page for page in PAGE_DEFINITIONS if page.module_code == "energy"]
    ledger = {
        "pages": {
            key: value
            for key, value in load_ledger()["pages"].items()
            if key.startswith("energy:")
        }
    }
    assert not lifecycle_catalog_errors(pages, ledger)


def test_reports_own_reading_queries_and_operations() -> None:
    for method, path, permission in (
        ("GET", "/input-fields", "query"),
        ("GET", "/input-readings", "query"),
        ("PUT", "/input-readings", "operate"),
        ("GET", "/input-number", "query"),
        ("PUT", "/input-number", "operate"),
        ("GET", "/reporting/workbook/history", "query"),
        ("GET", "/ledger-history/reading/{entity_id}", "query"),
    ):
        binding = api_binding_for_route(method, f"/api/v1/energy{path}")
        assert binding is not None and binding.permission == permission
        assert binding.page_keys == ("energy:reports",)


def test_entry_card_management_uses_only_energy_settings_permissions() -> None:
    settings = get_page_definition("energy:settings")
    assert settings is not None
    assert {action.key: action.name for action in settings.sensitive_actions} == {
        "sync_config": "管理飞书配置和消息发送",
    }
    for method, path, permission, action in (
        ("GET", "/bot-config", "query", None),
        ("GET", "/entry-card-settings", "query", None),
        ("GET", "/entry-card-calendar", "query", None),
        ("GET", "/notification-runs", "query", None),
        ("PUT", "/bot-config", "operate", "sync_config"),
        ("PUT", "/entry-card-settings", "operate", "sync_config"),
        ("POST", "/entry-card-sends", "operate", "sync_config"),
        ("POST", "/notification-runs/{record_id}/retry", "operate", "sync_config"),
    ):
        binding = api_binding_for_route(method, f"/api/v1/energy{path}")
        assert binding is not None
        assert binding.page_keys == ("energy:settings",)
        assert binding.permission == permission
        assert binding.sensitive_action == action


def test_card_receipt_retry_accepts_reports_operators_and_configuration_operators() -> (
    None
):
    listing = api_binding_for_route("GET", "/api/v1/energy/entry-card-receipts")
    assert listing is not None and listing.page_keys == ("energy:reports",)
    retry = api_binding_for_route(
        "POST", "/api/v1/energy/entry-card-receipts/{record_id}/retry"
    )
    assert retry is not None and retry.permission == "operate"
    assert retry.page_keys == ("energy:reports", "energy:settings")


def test_review_permission_is_retired_and_import_belongs_to_reports() -> None:
    for method in ("GET", "PUT"):
        assert api_binding_for_route(method, "/api/v1/energy/usage-reviews") is None

    reports = get_page_definition("energy:reports")
    assert reports is not None
    assert {action.key: action.name for action in reports.sensitive_actions}[
        "bulk_import"
    ] == "导入能源 Excel"
    settings_actions = load_ledger()["pages"]["energy:settings"]["actions"]
    assert settings_actions["bulk_import"]["status"] == "retired"
    for path in (
        "/imports/preview",
        "/imports/{batch_id}/confirm",
    ):
        binding = api_binding_for_route("POST", f"/api/v1/energy{path}")
        assert binding is not None
        assert binding.page_keys == ("energy:reports",)
        assert binding.permission == "operate"
        assert binding.sensitive_action == "bulk_import"


def test_removed_energy_pages_and_their_api_bindings() -> None:
    ledger = load_ledger()["pages"]
    for key in ("entry", "analysis", "data-quality"):
        page_key = f"energy:{key}"
        assert get_page_definition(page_key) is None
        assert ledger[page_key]["status"] == "retired"
        assert ledger[page_key]["route_path"] == f"/energy/{key}"

    for method, path in (
        ("GET", "/data-quality"),
        ("GET", "/reporting"),
        ("GET", "/reporting/metrics"),
        ("GET", "/reporting/export"),
        ("GET", "/reporting/trace/{fact_id}"),
        ("GET", "/ledger-history/{kind}/{entity_id}"),
        ("POST", "/imports/{batch_id}/prepare"),
    ):
        assert api_binding_for_route(method, f"/api/v1/energy{path}") is None


def test_energy_catalog_contains_only_supported_actions_and_mounted_routes() -> None:
    overview = get_page_definition("energy:ledger-overview")
    assert overview is not None and overview.sensitive_actions == ()
    binding = api_binding_for_route("GET", "/api/v1/energy/reporting/workbook/export")
    assert binding is not None
    assert binding.page_keys == ("energy:reports",)
    assert binding.permission == "operate"
    assert binding.sensitive_action == "sensitive_export"
    assert page_api_catalog_issues("energy").messages() == []


def test_monthly_workbook_changes_use_the_reports_operation_grant() -> None:
    for method, route in (("POST", "datasets"), ("PUT", "workbook")):
        binding = api_binding_for_route(method, f"/api/v1/energy/reporting/{route}")
        assert binding is not None
        assert binding.permission == "operate"
        assert binding.page_keys == ("energy:reports",)
