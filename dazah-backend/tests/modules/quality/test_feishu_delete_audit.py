from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import delete, select

from app.core.exceptions import AppException
from app.modules.quality.service import feishu_record_deletion
from app.modules.quality.service import quality_feishu_pages as pages
from app.platform.audit.models import AuditLog
from app.platform.audit.service import GeneralAuditLogService
from app.platform.identity.data_scope import current_page_actor
from app.platform.identity.models import User
from app.platform.integrations.feishu.client import FeishuApiError


def _install_bitable(monkeypatch: pytest.MonkeyPatch, delete_record: AsyncMock) -> None:
    monkeypatch.setattr(
        pages,
        "_resolve_runtime_entity",
        AsyncMock(
            return_value=(
                SimpleNamespace(app_id="sample-app", app_secret="synthetic"),
                SimpleNamespace(table_id="table-test", app_token="sample-base"),
            )
        ),
    )
    monkeypatch.setattr(
        pages,
        "BitableClient",
        lambda **_: SimpleNamespace(delete_record=delete_record),
    )


@pytest.mark.asyncio
async def test_delete_attempt_is_visible_to_another_transaction_before_remote_call(
    monkeypatch: pytest.MonkeyPatch, db_session, mirror_session_factory
) -> None:
    record_id = f"audit-test-{uuid4().hex}"
    target = (
        AuditLog.resource_type == "quality.feishu.validation_master_plan_2026",
        AuditLog.extra["feishu_record_id"].as_string() == record_id,
    )

    async def read_audit() -> dict[str, AuditLog]:
        async with mirror_session_factory() as session:
            rows = await session.scalars(select(AuditLog).where(*target))
            return {row.action: row for row in rows}

    async def remote(
        table_id: str, sent_record_id: str, *, retry: bool
    ) -> dict[str, object]:
        assert (table_id, sent_record_id, retry) == ("table-test", record_id, False)
        audit = await read_audit()
        assert set(audit) == {"feishu_record_delete_requested"}
        assert audit["feishu_record_delete_requested"].extra["status"] == "requested"
        return {"deleted": True, "record_id": record_id}

    _install_bitable(monkeypatch, AsyncMock(side_effect=remote))
    try:
        await pages._delete_entity_record(
            db_session, "validation_master_plan_2026", record_id
        )
        audit = await read_audit()
        attempt = audit["feishu_record_delete_requested"]
        result = audit["feishu_record_delete_result"]
        assert result.new_value == {"status": "succeeded"}
        assert result.extra == {
            "feishu_record_id": record_id,
            "feishu_table_id": "table-test",
            "attempt_id": str(attempt.id),
            "status": "succeeded",
        }
        async with mirror_session_factory() as session:
            page = await GeneralAuditLogService().list_logs(
                session, category="feishu", page=1, page_size=20, keyword=record_id
            )
        assert page.total == 2
        assert {item.summary["status"] for item in page.items} == {
            "requested",
            "succeeded",
        }
        assert all(item.summary["feishu_record_id"] == record_id for item in page.items)
    finally:
        async with mirror_session_factory() as session:
            await session.execute(delete(AuditLog).where(*target))
            await session.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("receipt", "error", "http_status", "outcome", "invalidate"),
    [
        (
            {"deleted": False, "record_id": "rec-test"},
            None,
            400,
            {"status": "failed", "reason": "not_deleted"},
            False,
        ),
        (
            {"deleted": True, "record_id": "different-record"},
            None,
            502,
            {"status": "unknown", "reason": "unconfirmed_receipt"},
            True,
        ),
        ({}, None, 502, {"status": "unknown", "reason": "unconfirmed_receipt"}, True),
        (
            None,
            FeishuApiError(1254043, "private provider diagnostic"),
            404,
            {"status": "failed", "provider_code": 1254043},
            True,
        ),
        (
            None,
            httpx.ReadTimeout("private provider diagnostic"),
            502,
            {"status": "unknown", "error_type": "ReadTimeout"},
            True,
        ),
        (
            None,
            httpx.HTTPStatusError(
                "private provider diagnostic",
                request=httpx.Request("DELETE", "http://test"),
                response=httpx.Response(503),
            ),
            502,
            {"status": "unknown", "provider_http_status": 503},
            True,
        ),
    ],
)
async def test_delete_failure_classifies_receipt_and_refreshes_only_relevant_snapshots(
    monkeypatch: pytest.MonkeyPatch,
    receipt: dict[str, Any] | None,
    error: Exception | None,
    http_status: int,
    outcome: dict[str, Any],
    invalidate: bool,
) -> None:
    remote = AsyncMock(return_value=receipt, side_effect=error)
    _install_bitable(monkeypatch, remote)
    audit = AsyncMock(return_value=SimpleNamespace(id=uuid4()))
    monkeypatch.setattr(feishu_record_deletion, "record_audit_log", audit)
    clear_cache = AsyncMock()
    monkeypatch.setattr(pages, "_invalidate_validation_list_cache", clear_cache)
    db = SimpleNamespace(commit=AsyncMock())
    actor = User(id=uuid4())
    actor_context = current_page_actor.set(actor)
    try:
        with pytest.raises(AppException) as failure:
            await pages.delete_validation_record_in_feishu(db, "rec-test", year=2026)
    finally:
        current_page_actor.reset(actor_context)

    assert failure.value.status_code == http_status
    assert "private provider diagnostic" not in failure.value.message
    remote.assert_awaited_once_with("table-test", "rec-test", retry=False)
    assert [call.kwargs["action"] for call in audit.await_args_list] == [
        "feishu_record_delete_requested",
        "feishu_record_delete_result",
    ]
    assert all(call.kwargs["user_id"] == actor.id for call in audit.await_args_list)
    assert audit.await_args.kwargs["new_value"] == outcome
    assert db.commit.await_count == 2
    if invalidate:
        clear_cache.assert_awaited_once_with("validation_master_plan_2026")
    else:
        clear_cache.assert_not_awaited()


@pytest.mark.asyncio
async def test_delete_does_not_send_request_if_attempt_commit_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    remote = AsyncMock()
    _install_bitable(monkeypatch, remote)
    audit = AsyncMock(return_value=SimpleNamespace(id=uuid4()))
    monkeypatch.setattr(feishu_record_deletion, "record_audit_log", audit)
    db = SimpleNamespace(
        commit=AsyncMock(side_effect=RuntimeError("audit unavailable"))
    )

    with pytest.raises(RuntimeError, match="audit unavailable"):
        await pages._delete_entity_record(db, "validation_master_plan", "rec-test")

    remote.assert_not_awaited()
    assert audit.await_args.kwargs["action"] == "feishu_record_delete_requested"


@pytest.mark.asyncio
async def test_failed_result_audit_does_not_erase_confirmed_deletion(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    remote = AsyncMock(return_value={"deleted": True, "record_id": "rec-test"})
    _install_bitable(monkeypatch, remote)
    attempt_id = uuid4()
    audit = AsyncMock(
        side_effect=[
            SimpleNamespace(id=attempt_id),
            RuntimeError("private audit error"),
        ]
    )
    monkeypatch.setattr(feishu_record_deletion, "record_audit_log", audit)
    db = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())
    clear_cache = AsyncMock()
    monkeypatch.setattr(pages, "_invalidate_validation_list_cache", clear_cache)

    await pages.delete_validation_record_in_feishu(db, "rec-test")

    remote.assert_awaited_once()
    db.commit.assert_awaited_once()
    db.rollback.assert_awaited_once()
    clear_cache.assert_awaited_once_with("validation_master_plan")
    assert str(attempt_id) in caplog.text
    assert "outcome=succeeded" in caplog.text
    assert "private audit error" not in caplog.text


@pytest.mark.asyncio
async def test_cancelled_delete_keeps_pending_attempt_and_refreshes_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_bitable(monkeypatch, AsyncMock(side_effect=asyncio.CancelledError))
    audit = AsyncMock(return_value=SimpleNamespace(id=uuid4()))
    monkeypatch.setattr(feishu_record_deletion, "record_audit_log", audit)
    db = SimpleNamespace(commit=AsyncMock())
    clear_cache = AsyncMock()
    monkeypatch.setattr(pages, "_invalidate_validation_list_cache", clear_cache)

    with pytest.raises(asyncio.CancelledError):
        await pages.delete_validation_record_in_feishu(db, "rec-test")

    db.commit.assert_awaited_once()
    assert audit.await_args.kwargs["action"] == "feishu_record_delete_requested"
    clear_cache.assert_awaited_once_with("validation_master_plan")
