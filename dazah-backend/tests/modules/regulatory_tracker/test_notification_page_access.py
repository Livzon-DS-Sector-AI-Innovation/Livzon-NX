from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from httpx import AsyncClient

from app.main import app
from app.modules.regulatory_tracker.api import routes
from app.modules.regulatory_tracker.schemas import TrackerManualSyncStateRead
from app.modules.regulatory_tracker.schemas.notification import (
    RegulatoryTrackerNotificationRecipientOption,
    RegulatoryTrackerNotificationSettingRead,
)
from app.modules.regulatory_tracker.schemas.tracker_page import (
    TrackerAnalysisJobRead,
    TrackerSummaryBackfillJobAccepted,
    TrackerSummaryBackfillJobRead,
    TrackerSyncStartRead,
)
from app.modules.regulatory_tracker.services.notification_service import (
    RegulatoryTrackerNotificationService,
)
from app.platform.identity.deps import get_current_user
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.schemas import EffectivePageGrantOut, PageDataScopeInput

_SETTINGS = "registration:registration-settings"
_LEDGER = "registration:regulation"
_DOCS = "/api/v1/regulatory-documents"
_CONFIG = f"{_DOCS}/notification-settings"
_RECIPIENTS = f"{_DOCS}/notification-recipients"


@pytest.mark.asyncio
async def test_sync_receipt_keeps_query_and_trigger_permissions(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    actor = SimpleNamespace(id=uuid4(), name="合成抓取权限用户", role="user")
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: actor)
    permissions = ["access"]
    actions: list[str] = []

    async def grants(*_args, **_kwargs):
        return [EffectivePageGrantOut(
            page_key=_LEDGER, module_code="registration", permissions=permissions,
            sensitive_actions=actions,
            data_scope=PageDataScopeInput(scope_type="not_applicable"),
            source="user",
        )]

    monkeypatch.setattr(PagePermissionService, "effective_grants", grants)
    job_id = uuid4()
    lookup = AsyncMock(return_value=TrackerManualSyncStateRead(
        job_id=job_id, status="running", started_at=None, completed_at=None,
        result=None, error=None,
    ))
    submit = AsyncMock(return_value=TrackerSyncStartRead(
        job_id=job_id, status="started", message="已启动", max_wait_ms=660_000,
    ))
    monkeypatch.setattr(routes, "get_manual_sync_status", lookup)
    monkeypatch.setattr(routes, "start_manual_sync", submit)
    path = f"{_DOCS}/sync"
    receipt = f"{path}/status?jobId={job_id}"
    headers = {"X-Dazah-Page-Key": _LEDGER}
    assert (await client.get(receipt, headers=headers)).status_code == 403
    lookup.assert_not_awaited()

    permissions.append("query")
    read = await client.get(receipt, headers=headers)
    assert read.status_code == 200
    assert read.json()["data"]["job_id"] == str(job_id)
    lookup.assert_awaited_once_with(job_id)
    assert (await client.post(path, headers=headers)).status_code == 403
    permissions.append("operate")
    assert (await client.post(path, headers=headers)).status_code == 403
    submit.assert_not_awaited()
    actions.append("sync_config")
    assert (await client.post(path, headers=headers)).status_code == 200
    submit.assert_awaited_once_with(2)


@pytest.mark.asyncio
async def test_settings_and_ledger_have_separate_notification_permissions(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=uuid4(), name="测试配置人员", role="user",
    )
    pages = [_SETTINGS]
    permissions = ["access", "query"]
    actions: list[str] = []

    async def grants(*args, **kwargs):
        return [
            EffectivePageGrantOut(
                page_key=page, module_code="registration", permissions=permissions,
                sensitive_actions=actions, data_scope=PageDataScopeInput(
                    scope_type="not_applicable",
                ), source="user",
            )
            for page in pages
        ]

    monkeypatch.setattr(PagePermissionService, "effective_grants", grants)
    setting = RegulatoryTrackerNotificationSettingRead(
        is_enabled=True, recent_days=7, recipient_open_id="ou_synthetic",
        recipient_name="测试接收人", recipient_department="QA", schedule_time="10:00",
        pending_count=3, header_template="内部消息模板",
    )
    service = RegulatoryTrackerNotificationService
    monkeypatch.setattr(service, "get_notification_settings", AsyncMock(
        return_value=setting,
    ))
    monkeypatch.setattr(service, "list_notification_recipient_options", AsyncMock(
        return_value=[RegulatoryTrackerNotificationRecipientOption(
            open_id="ou_synthetic", name="测试接收人", department="QA",
            enterprise_email="synthetic@example.invalid",
        )],
    ))
    save = AsyncMock(return_value=setting)
    preview = AsyncMock(return_value={"sent": True, "recipient_name": "QA",
                                      "detail": "测试替身已接收"})
    monkeypatch.setattr(service, "update_notification_settings", save)
    monkeypatch.setattr(service, "send_test_notification", preview)

    headers = {"X-Dazah-Page-Key": _SETTINGS}
    result = await client.get(_CONFIG, headers=headers)
    assert result.status_code == 200
    assert result.json()["data"]["header_template"] == "内部消息模板"
    result = await client.get(_RECIPIENTS, headers=headers)
    assert result.status_code == 200
    assert result.json()["data"] == [
        {"open_id": "ou_synthetic", "name": "测试接收人", "department": "QA"},
    ]

    payload = {"is_enabled": True, "recent_days": 7,
               "recipient_open_id": "ou_synthetic"}
    for grants_to_add in ([], ["operate"]):
        permissions.extend(grants_to_add)
        result = await client.put(_CONFIG, headers=headers, json=payload)
        assert result.status_code == 403
        result = await client.post(f"{_CONFIG}/test", headers=headers, json=payload)
        assert result.status_code == 403
    save.assert_not_awaited()
    preview.assert_not_awaited()
    actions.append("sync_config")
    assert (await client.put(_CONFIG, headers=headers, json=payload)).status_code == 200
    result = await client.post(f"{_CONFIG}/test", headers=headers, json=payload)
    assert result.status_code == 200
    assert result.json()["data"]["sent"] is True
    assert save.await_count == preview.await_count == 1

    pages[:] = [_LEDGER]
    headers = {"X-Dazah-Page-Key": _LEDGER}
    result = await client.get(f"{_DOCS}/notification-status", headers=headers)
    assert result.status_code == 200
    assert result.json()["data"] == {
        "is_enabled": True, "schedule_time": "10:00", "pending_count": 3,
        "recipient_name": "测试接收人", "recipient_department": "QA",
    }
    assert (await client.get(f"{_DOCS}?pageSize=1", headers=headers)).status_code == 200
    assert (await client.get(_CONFIG, headers=headers)).status_code == 403
    assert (await client.get(_RECIPIENTS, headers=headers)).status_code == 403
    assert (await client.put(_CONFIG, headers=headers, json=payload)).status_code == 403
    result = await client.post(f"{_CONFIG}/test", headers=headers, json=payload)
    assert result.status_code == 403
    assert save.await_count == preview.await_count == 1

    actions.clear()
    job_id = uuid4()
    start_sync = AsyncMock(return_value=TrackerSyncStartRead(
        job_id=job_id, status="running", message="已有抓取任务正在执行",
        max_wait_ms=2000,
    ))
    monkeypatch.setattr(routes, "start_manual_sync", start_sync)
    result = await client.post(f"{_DOCS}/sync", headers=headers)
    assert result.status_code == 403
    start_sync.assert_not_awaited()
    actions.append("sync_config")
    result = await client.post(f"{_DOCS}/sync", headers=headers)
    assert result.status_code == 200
    assert result.json()["data"]["status"] == "running"
    assert result.json()["data"]["job_id"] == str(job_id)
    start_sync.assert_awaited_once_with(2)

    actions.clear()
    monkeypatch.setattr(routes, "get_manual_sync_status", AsyncMock(
        return_value=TrackerManualSyncStateRead(
            job_id=job_id, status="completed", started_at=1, completed_at=2,
            result=None, error=None,
        ),
    ))
    result = await client.get(f"{_DOCS}/sync/status?jobId={job_id}", headers=headers)
    assert result.status_code == 200
    assert result.json()["data"]["status"] == "completed"


@pytest.mark.asyncio
async def test_analysis_job_reads_require_the_matching_analysis_permission(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    actor_id, doc_id, job_id = uuid4(), uuid4(), uuid4()
    actor = SimpleNamespace(id=actor_id, name="合成分析权限用户", role="user")
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: actor)
    permissions = ["access", "query"]
    actions: list[str] = []

    async def grants(*_args, **_kwargs):
        return [EffectivePageGrantOut(
            page_key=_LEDGER, module_code="registration", permissions=permissions,
            sensitive_actions=actions,
            data_scope=PageDataScopeInput(scope_type="not_applicable"),
            source="user",
        )]

    monkeypatch.setattr(PagePermissionService, "effective_grants", grants)
    lookup = AsyncMock(
        return_value=TrackerAnalysisJobRead(job_id=job_id, status="running"),
    )
    monkeypatch.setattr(routes, "get_analysis_job", lookup)
    single = f"{_DOCS}/{doc_id}/analysis-jobs/{job_id}"
    batch = f"{_DOCS}/analysis-jobs/{job_id}"
    headers = {"X-Dazah-Page-Key": _LEDGER}
    assert (await client.get(single, headers=headers)).status_code == 403
    assert (await client.get(batch, headers=headers)).status_code == 403
    lookup.assert_not_awaited()

    permissions.append("operate")
    assert (await client.get(single, headers=headers)).status_code == 200
    lookup.assert_awaited_once_with(actor_id, job_id, document_id=doc_id)
    assert (await client.get(batch, headers=headers)).status_code == 403
    actions.append("sync_config")
    assert (await client.get(batch, headers=headers)).status_code == 200
    assert lookup.await_count == 2
    assert lookup.await_args.args == (actor_id, job_id)


@pytest.mark.asyncio
async def test_summary_backfill_submission_and_status_require_sync_config(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    actor = SimpleNamespace(id=uuid4(), name="合成回填权限用户", role="user")
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: actor)
    actions: list[str] = []

    async def grants(*_args, **_kwargs):
        return [EffectivePageGrantOut(
            page_key=_LEDGER, module_code="registration",
            permissions=["access", "query", "operate"], sensitive_actions=actions,
            data_scope=PageDataScopeInput(scope_type="not_applicable"), source="user",
        )]

    monkeypatch.setattr(PagePermissionService, "effective_grants", grants)
    job_id = uuid4()
    submit = AsyncMock(return_value=TrackerSummaryBackfillJobAccepted(job_id=job_id))
    lookup = AsyncMock(return_value=TrackerSummaryBackfillJobRead(
        job_id=job_id, status="running",
    ))
    monkeypatch.setattr(routes, "submit_summary_backfill", submit)
    monkeypatch.setattr(routes, "get_summary_backfill_job", lookup)
    path = f"{_DOCS}/backfill-summaries"
    status = f"{path}/{job_id}"
    headers = {"X-Dazah-Page-Key": _LEDGER}
    assert (await client.post(path, headers=headers)).status_code == 403
    assert (await client.get(status, headers=headers)).status_code == 403
    submit.assert_not_awaited()
    lookup.assert_not_awaited()

    actions.append("sync_config")
    assert (await client.post(path, headers=headers)).status_code == 202
    assert (await client.get(status, headers=headers)).status_code == 200
    submit.assert_awaited_once_with(actor.id, 200, None)
    lookup.assert_awaited_once_with(actor.id, job_id)
