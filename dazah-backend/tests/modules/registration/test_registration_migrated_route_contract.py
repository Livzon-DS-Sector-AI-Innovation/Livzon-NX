from fastapi.routing import APIRoute

from app.main import app
from app.modules.registration.repository import AuthorizationLedgerRepository
from app.modules.registration.service import AuthorizationLetterService
from app.platform.identity.page_policy import api_binding_for_route


def _paths(prefix: str) -> set[str]:
    return {
        route.path
        for route in app.routes
        if isinstance(route, APIRoute) and route.path.startswith(prefix)
    }


def test_migrated_registration_and_legacy_routes_are_mounted() -> None:
    paths = _paths("/api/v1/registration")

    assert "/api/v1/registration/project-ledger/workbook/import" in paths
    assert "/api/v1/registration/certificate-management/workbook/import" in paths
    assert "/api/v1/registration/knowledge/articles/{article_id}/attachments" in paths
    assert "/api/v1/registration/reference-standards/generate" in paths
    assert "/api/v1/registration/supplementary-replies/generate" in paths
    assert "/api/v1/registration/validation-audit/tasks/{task_id}/files" in paths


def test_validation_audit_detail_uses_existing_query_scope() -> None:
    task_path = "/api/v1/registration/validation-audit/tasks/{task_id}"
    detail_path = f"{task_path}/detail"
    assert detail_path in _paths(task_path)
    task_binding = api_binding_for_route("GET", task_path)
    detail_binding = api_binding_for_route("GET", detail_path)
    assert task_binding is not None and detail_binding is not None
    assert detail_binding.page_keys == task_binding.page_keys
    assert detail_binding.permission == task_binding.permission == "query"
    assert detail_binding.scope_adapter == task_binding.scope_adapter


def test_grouped_authorization_ledger_declares_its_rows_and_summary() -> None:
    spec = app.openapi()
    route = spec["paths"]["/api/v1/registration/authorization-letters/ledger"]["get"]
    response = route["responses"]["200"]["content"]["application/json"]["schema"]
    assert response == {"$ref": "#/components/schemas/AuthorizationLedgerListResponse"}
    models = spec["components"]["schemas"]
    envelope = models["AuthorizationLedgerListResponse"]
    assert envelope["properties"]["data"]["items"] == {
        "$ref": "#/components/schemas/AuthorizationLedgerMainRead",
    }
    assert "meta" in envelope["required"]
    assert models["AuthorizationLedgerListMeta"]["properties"]["summary"] == {
        "$ref": "#/components/schemas/AuthorizationLedgerGroupedOverview",
    }
    assert "updates" in models["AuthorizationLedgerMainRead"]["required"]


def test_grouped_ledger_has_no_runtime_reconciliation_from_flat_history() -> None:
    assert not hasattr(
        AuthorizationLetterService, "backfill_grouped_ledger_from_legacy",
    )
    assert not hasattr(
        AuthorizationLedgerRepository, "list_legacy_entries_for_backfill",
    )


def test_generated_downloads_publish_binary_and_unavailable_responses() -> None:
    spec = app.openapi()
    docx = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    for family, parameter in (
        ("authorization-letters", "letter_id"),
        ("supplementary-replies", "reply_id"),
        ("reference-standards", "record_id"),
    ):
        path = f"/api/v1/registration/{family}/{{{parameter}}}/download"
        responses = spec["paths"][path]["get"]["responses"]
        assert {"200", "206", "404", "416", "503"} <= responses.keys()
        media_types = {docx}
        if family == "authorization-letters":
            media_types.add("application/msword")
        for status, expected in (
            ("200", media_types), ("206", media_types | {"multipart/byteranges"}),
        ):
            assert responses[status]["content"] == dict.fromkeys(
                expected, {"schema": {"type": "string", "format": "binary"}},
            )
        assert responses["503"]["content"]["application/json"]["schema"] == {
            "$ref": "#/components/schemas/GeneratedDocumentUnavailable",
        }
