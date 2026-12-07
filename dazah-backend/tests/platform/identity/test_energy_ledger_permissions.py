from app.platform.identity.page_lifecycle import lifecycle_catalog_errors, load_ledger
from app.platform.identity.page_policy import (
    PAGE_DEFINITIONS,
    api_binding_for_route,
    get_page_definition,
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
    assert "energy:reports" not in entry.page_keys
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


def test_merged_ledger_keeps_entry_and_query_permissions_separate() -> None:
    entry = get_page_definition("energy:entry")
    report = get_page_definition("energy:reports")
    assert entry is not None and report is not None
    assert entry.page_name == "原始数据填写"
    assert report.page_name == "能源报表"
    assert entry.route_path == "/energy/entry"
    assert report.route_path == "/energy/reports"
    write = api_binding_for_route("PUT", "/api/v1/energy/input-readings")
    assert write is not None
    assert "energy:entry" in write.page_keys
    assert "energy:reports" not in write.page_keys


def test_entry_card_management_uses_only_energy_settings_permissions() -> None:
    for method, path, permission in (
        ("GET", "/entry-card-settings", "query"),
        ("PUT", "/entry-card-settings", "operate"),
        ("POST", "/entry-card-sends", "operate"),
    ):
        binding = api_binding_for_route(method, f"/api/v1/energy{path}")
        assert binding is not None
        assert binding.page_keys == ("energy:settings",)
        assert binding.permission == permission


def test_card_receipt_retry_accepts_entry_operators_and_configuration_operators() -> (
    None
):
    listing = api_binding_for_route("GET", "/api/v1/energy/entry-card-receipts")
    assert listing is not None and listing.page_keys == ("energy:entry",)
    retry = api_binding_for_route(
        "POST", "/api/v1/energy/entry-card-receipts/{record_id}/retry"
    )
    assert retry is not None and retry.permission == "operate"
    assert retry.page_keys == ("energy:entry", "energy:settings")


def test_review_permission_is_retired_and_import_keeps_settings_grant() -> None:
    for method in ("GET", "PUT"):
        assert api_binding_for_route(method, "/api/v1/energy/usage-reviews") is None

    for path in ("/imports/preview", "/imports/{batch_id}/confirm"):
        binding = api_binding_for_route("POST", f"/api/v1/energy{path}")
        assert binding is not None
        assert binding.page_keys == ("energy:settings",)
        assert binding.permission == "operate"


def test_removed_energy_pages_and_their_api_bindings() -> None:
    ledger = load_ledger()["pages"]
    for key in ("analysis", "data-quality"):
        page_key = f"energy:{key}"
        assert get_page_definition(page_key) is None
        assert ledger[page_key]["status"] == "retired"
        assert ledger[page_key]["route_path"] == f"/energy/{key}"

    quality = api_binding_for_route("GET", "/api/v1/energy/data-quality")
    assert quality is not None
    assert quality.page_keys == ("energy:settings",)
    assert quality.permission == "query"
    export = api_binding_for_route("GET", "/api/v1/energy/reporting/export")
    assert export is not None
    assert export.page_keys == ("energy:reports",)


def test_workbook_number_entry_uses_entry_grants() -> None:
    for method, permission in (("GET", "query"), ("PUT", "operate")):
        binding = api_binding_for_route(method, "/api/v1/energy/input-number")
        assert binding is not None and binding.permission == permission
        assert binding.page_keys == ("energy:entry", "energy:settings")


def test_monthly_workbook_changes_use_the_reports_operation_grant() -> None:
    for method, route in (("POST", "datasets"), ("PUT", "workbook")):
        binding = api_binding_for_route(method, f"/api/v1/energy/reporting/{route}")
        assert binding is not None
        assert binding.permission == "operate"
        assert binding.page_keys == ("energy:reports",)
