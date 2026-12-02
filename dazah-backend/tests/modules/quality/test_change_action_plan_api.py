from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient, ReadTimeout
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.main import app
from app.modules.quality import repository
from app.modules.quality.models.change_action_plan import ChangeActionPlan
from app.modules.quality.models.change_control import ChangeControl
from app.modules.quality.service import change_action_plan as plans
from app.platform.audit.models import AuditLog
from app.platform.identity.deps import get_current_user
from app.platform.integrations.feishu.client import FeishuApiError


@pytest.fixture(autouse=True)
async def _clean_change_action_plans(
    db_session: AsyncSession,
) -> AsyncIterator[Any]:
    await db_session.execute(text("CREATE SCHEMA IF NOT EXISTS quality"))
    await db_session.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS quality.quality_change_controls (
                serial_number VARCHAR(50),
                change_code VARCHAR(100) NOT NULL UNIQUE,
                applicant_department VARCHAR(100),
                change_object VARCHAR(255),
                change_content TEXT,
                impact_assessment TEXT,
                change_level VARCHAR(50),
                application_date DATE,
                planned_approval_date DATE,
                execution_date DATE,
                closure_date DATE,
                id UUID PRIMARY KEY,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                created_by UUID NULL,
                updated_by UUID NULL,
                is_deleted BOOLEAN NOT NULL DEFAULT FALSE
            )
            """
        )
    )
    await db_session.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS quality.quality_change_action_plans (
                id UUID PRIMARY KEY,
                change_id UUID NULL,
                change_code VARCHAR(100) NOT NULL,
                project_name VARCHAR(255) NOT NULL,
                related_work TEXT NULL,
                owner_name VARCHAR(100) NULL,
                owner_user_id VARCHAR(100) NULL,
                owner_avatar_url VARCHAR(512) NULL,
                director_name VARCHAR(100) NULL,
                director_user_id VARCHAR(100) NULL,
                director_avatar_url VARCHAR(512) NULL,
                deadline_date DATE NULL,
                status VARCHAR(100) NULL,
                delay_flag VARCHAR(100) NULL,
                delayed_deadline_date DATE NULL,
                feishu_record_id VARCHAR(100) NULL,
                sync_status VARCHAR(20) NOT NULL DEFAULT 'pending',
                sync_error TEXT NULL,
                pending_feishu_fields VARCHAR(64)[] NULL,
                feishu_create_fields JSONB NULL,
                feishu_source_key VARCHAR(64) NULL,
                feishu_source_updated_at TIMESTAMPTZ NULL,
                last_synced_at TIMESTAMPTZ NULL,
                reminder_enabled BOOLEAN NOT NULL DEFAULT TRUE,
                reminder_status VARCHAR(20) NOT NULL DEFAULT 'pending',
                last_reminded_at TIMESTAMPTZ NULL,
                reminder_confirmed_at TIMESTAMPTZ NULL,
                reminder_confirmed_by VARCHAR(100) NULL,
                reminder_message_id VARCHAR(100) NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                created_by UUID NULL,
                updated_by UUID NULL,
                is_deleted BOOLEAN NOT NULL DEFAULT FALSE
            )
            """
        )
    )
    await db_session.execute(
        text(
            """
            ALTER TABLE quality.quality_change_action_plans
            ADD COLUMN IF NOT EXISTS reminder_enabled BOOLEAN NOT NULL DEFAULT TRUE,
            ADD COLUMN IF NOT EXISTS reminder_status VARCHAR(20) NOT NULL DEFAULT
            'pending',
            ADD COLUMN IF NOT EXISTS last_reminded_at TIMESTAMPTZ NULL,
            ADD COLUMN IF NOT EXISTS reminder_confirmed_at TIMESTAMPTZ NULL,
            ADD COLUMN IF NOT EXISTS reminder_confirmed_by VARCHAR(100) NULL,
            ADD COLUMN IF NOT EXISTS reminder_message_id VARCHAR(100) NULL,
            ADD COLUMN IF NOT EXISTS owner_avatar_url VARCHAR(512) NULL,
            ADD COLUMN IF NOT EXISTS director_avatar_url VARCHAR(512) NULL
            """
        )
    )
    await db_session.execute(text("DELETE FROM quality.quality_change_action_plans"))
    await db_session.execute(ChangeControl.__table__.delete())  # type: ignore[attr-defined]
    await db_session.commit()
    yield
    await db_session.execute(text("DELETE FROM quality.quality_change_action_plans"))
    await db_session.execute(
        ChangeControl.__table__.delete()  # type: ignore[attr-defined]
    )
    await db_session.commit()


@pytest.mark.anyio
async def test_change_action_plan_api_roundtrip(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fake_upsert(self: Any, db: Any, plan: Any, **_kwargs: Any) -> Any:  # noqa: ANN001
        return f"rec_{plan.id.hex[:8]}"

    monkeypatch.setattr(
        "app.modules.quality.service.change_action_plan.ChangeActionPlanFeishuSync.upsert_record",
        _fake_upsert,
    )

    change = ChangeControl(
        id=uuid.uuid4(),
        change_code="BG-PLAN-002",
        applicant_department="工程部",
    )
    db_session.add(change)
    await db_session.commit()

    create_response = await client.post(
        "/api/v1/quality/change-action-plans",
        json={
            "change_id": str(change.id),
            "change_code": "BG-PLAN-002",
            "project_name": "验证报告修订",
            "related_work": "补充偏差影响评估",
            "owner_name": "李四",
            "status": "未启动",
        },
    )
    assert create_response.status_code == 200
    plan_id = create_response.json()["data"]["id"]
    assert create_response.json()["data"]["sync_status"] == "synced"
    assert create_response.json()["data"]["reminder_status"] == "pending"

    list_response = await client.get(
        "/api/v1/quality/change-action-plans",
        params={"change_code": "BG-PLAN-002"},
    )
    assert list_response.status_code == 200
    assert list_response.json()["meta"]["total"] == 1

    detail_response = await client.get(
        f"/api/v1/quality/changes/{change.id}/action-plans"
    )
    assert detail_response.status_code == 200
    assert detail_response.json()["data"][0]["id"] == plan_id

    update_response = await client.put(
        f"/api/v1/quality/change-action-plans/{plan_id}",
        json={
            "status": "推进中",
            "deadline_date": date(2026, 7, 10).isoformat(),
        },
    )
    assert update_response.status_code == 200
    assert update_response.json()["data"]["status"] == "推进中"


@pytest.mark.anyio
async def test_change_plan_writes_only_changed_fields_and_can_clear_a_date(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = ChangeActionPlan(
        change_code="BG-DELTA",
        project_name="既有计划",
        related_work="原工作",
        status="推进中",
        deadline_date=date(2026, 7, 10),
        feishu_record_id="rec-delta",
        sync_status="synced",
        owner_user_id="ou_placeholder",
        feishu_source_updated_at=datetime.fromtimestamp(1783650000, tz=UTC),
    )
    db_session.add(plan)
    await db_session.commit()
    remote = SimpleNamespace(
        app_token="test-base",
        get_record=AsyncMock(
            side_effect=[
                {
                    "record_id": "rec-delta",
                    "last_modified_time": 1783650000000,
                    "fields": {"项目截止时间": 1783641600000},
                },
                {
                    "record_id": "rec-delta",
                    "last_modified_time": 1783650000001,
                    "fields": {},
                },
            ]
        ),
        update_record=AsyncMock(return_value={"record_id": "rec-delta"}),
    )
    monkeypatch.setattr(
        plans.feishu_sync,
        "_resolve_runtime",
        AsyncMock(return_value=(remote, "plan-table")),
    )
    monkeypatch.setattr(
        plans, "_build_user_field", AsyncMock(return_value=[{"id": "ou_placeholder"}])
    )

    response = await client.put(
        f"/api/v1/quality/change-action-plans/{plan.id}",
        json={"deadline_date": None},
    )

    assert response.status_code == 200
    assert response.json()["data"]["sync_status"] == "synced"
    remote.update_record.assert_awaited_once_with(
        "plan-table",
        "rec-delta",
        {"项目截止时间": None},
        user_id_type="open_id",
        retry=False,
    )
    assert remote.get_record.await_count == 2

    remote.update_record.reset_mock()
    reminder = await client.put(
        f"/api/v1/quality/change-action-plans/{plan.id}",
        json={"reminder_enabled": False},
    )
    assert reminder.status_code == 200
    assert reminder.json()["data"]["reminder_enabled"] is False
    assert reminder.json()["data"]["sync_status"] == "synced"
    remote.update_record.assert_not_awaited()


@pytest.mark.anyio
async def test_change_plan_defers_automatic_write_after_a_remote_edit(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = {
        "record_id": "rec-version-conflict",
        "last_modified_time": 1783650000000,
        "fields": {"变更控制号": "BG-VERSION", "项目名称": "计划", "状态": "未启动"},
    }
    newer = {
        **record,
        "last_modified_time": 1783650000001,
        "fields": {**record["fields"], "状态": "飞书已修改"},
    }
    remote = SimpleNamespace(
        app_token="test-base",
        search_records_page=AsyncMock(
            return_value={"items": [record], "has_more": False}
        ),
        get_record=AsyncMock(return_value=newer),
        update_record=AsyncMock(return_value={"record_id": record["record_id"]}),
    )
    monkeypatch.setattr(
        plans.feishu_sync,
        "_resolve_runtime",
        AsyncMock(return_value=(remote, "plan-table")),
    )
    assert (
        await client.post("/api/v1/quality/change-action-plans/sync-from-feishu")
    ).status_code == 200
    plan = await db_session.scalar(
        select(ChangeActionPlan).where(
            ChangeActionPlan.feishu_record_id == record["record_id"]
        )
    )
    assert plan is not None
    path = f"/api/v1/quality/change-action-plans/{plan.id}"

    saved = await client.put(path, json={"status": "本地已修改"})
    assert saved.status_code == 200
    assert saved.json()["data"]["status"] == "本地已修改"
    remote.update_record.assert_not_awaited()
    assert "上次同步后已修改" in saved.json()["data"]["sync_error"]
    assert saved.json()["data"]["sync_status"] == "failed"

    remote.update_record.return_value = {
        **newer,
        "last_modified_time": 1783650000002,
        "fields": {"状态": "本地已修改"},
    }
    retried = await client.post(f"{path}/sync-to-feishu")
    assert retried.status_code == 200
    assert retried.json()["data"]["sync_status"] == "synced"
    remote.update_record.assert_awaited_once_with(
        "plan-table",
        record["record_id"],
        {"状态": "本地已修改"},
        user_id_type="open_id",
        retry=False,
    )
    assert remote.search_records_page.await_args.kwargs["automatic_fields"] is True
    assert remote.get_record.await_args.kwargs["automatic_fields"] is True


@pytest.mark.anyio
async def test_change_plan_pull_ignores_duplicate_and_older_snapshots(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    latest = {
        "record_id": "rec-version-pull",
        "last_modified_time": 1783650000001,
        "fields": {"变更控制号": "BG-PULL", "项目名称": "计划", "状态": "推进中"},
    }
    remote = SimpleNamespace(
        app_token="test-base",
        search_records_page=AsyncMock(
            return_value={"items": [latest], "has_more": False}
        ),
    )
    monkeypatch.setattr(
        plans.feishu_sync,
        "_resolve_runtime",
        AsyncMock(return_value=(remote, "plan-table")),
    )
    path = "/api/v1/quality/change-action-plans/sync-from-feishu"
    assert (await client.post(path)).status_code == 200
    for version in (1783650000001, 1783650000000, None):
        stale = {
            **latest,
            "last_modified_time": version,
            "fields": {**latest["fields"], "状态": "旧快照"},
        }
        remote.search_records_page.return_value = {"items": [stale], "has_more": False}
        pulled = await client.post(path)
        assert pulled.status_code == 200
        assert pulled.json()["data"]["skipped_stale"] == 1
        plan = await db_session.scalar(
            select(ChangeActionPlan)
            .where(ChangeActionPlan.feishu_record_id == latest["record_id"])
            .execution_options(populate_existing=True)
        )
        assert plan is not None and plan.status == "推进中"

    newer = {
        **latest,
        "last_modified_time": 1783650000002,
        "fields": {**latest["fields"], "状态": "已完成"},
    }
    remote.search_records_page.return_value = {"items": [newer], "has_more": False}
    assert (await client.post(path)).json()["data"]["synced"] == 1
    await db_session.refresh(plan)
    assert plan.status == "已完成"
    remote.app_token = "another-test-base"
    newer["last_modified_time"] += 1
    newer["fields"]["状态"] = "不同来源"
    assert (await client.post(path)).json()["data"]["failed"] == 1
    await db_session.refresh(plan)
    assert plan.status == "已完成"
    remote.get_record = AsyncMock()
    remote.update_record = AsyncMock()
    wrong_source = await client.put(
        f"/api/v1/quality/change-action-plans/{plan.id}", json={"status": "本地修改"}
    )
    assert wrong_source.status_code == 200
    assert "飞书表来源已变更" in wrong_source.json()["data"]["sync_error"]
    remote.get_record.assert_not_awaited()
    remote.update_record.assert_not_awaited()
    remote.delete_record = AsyncMock()
    monkeypatch.setattr(plans, "record_audit_log", AsyncMock())
    deleted = await client.delete(f"/api/v1/quality/change-action-plans/{plan.id}")
    assert deleted.status_code == 200
    assert deleted.json()["data"] == {"success": True, "feishu_status": "failed"}
    remote.delete_record.assert_not_awaited()
    await db_session.refresh(plan)
    assert plan.is_deleted


@pytest.mark.anyio
async def test_change_plan_pull_keeps_the_baseline_of_an_in_flight_save(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    applied = datetime.fromtimestamp(1783650000, tz=UTC)
    plan = ChangeActionPlan(
        change_code="BG-IN-FLIGHT",
        project_name="计划",
        status="本地修改",
        owner_name="原负责人",
        feishu_record_id="rec-in-flight",
        sync_status="pending",
        pending_feishu_fields=["status"],
        feishu_source_updated_at=applied,
    )
    db_session.add(plan)
    await db_session.commit()
    remote = SimpleNamespace(
        app_token="test-base",
        search_records_page=AsyncMock(
            return_value={
                "items": [
                    {
                        "record_id": "rec-in-flight",
                        "last_modified_time": 1783650000001,
                        "fields": {"状态": "飞书修改", "总负责人": "新负责人"},
                    },
                ],
                "has_more": False,
            }
        ),
    )
    monkeypatch.setattr(
        plans.feishu_sync,
        "_resolve_runtime",
        AsyncMock(return_value=(remote, "plan-table")),
    )
    pulled = await client.post("/api/v1/quality/change-action-plans/sync-from-feishu")
    assert pulled.status_code == 200
    assert pulled.json()["data"]["skipped_pending"] == 1
    await db_session.refresh(plan)
    assert plan.feishu_source_updated_at == applied
    assert plan.pending_feishu_fields == ["status"]
    assert plan.status == "本地修改"
    assert plan.owner_name == "原负责人"


@pytest.mark.anyio
async def test_change_plan_retry_confirms_already_written_fields_without_repeating_put(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = ChangeActionPlan(
        change_code="BG-WRITE-READBACK",
        project_name="计划",
        status="未启动",
        feishu_record_id="rec-readback",
        sync_status="synced",
        feishu_source_updated_at=datetime.fromtimestamp(1783650000, tz=UTC),
    )
    db_session.add(plan)
    await db_session.commit()
    source = {
        "record_id": "rec-readback",
        "last_modified_time": 1783650000000,
        "fields": {"状态": "未启动"},
    }
    updated = {
        **source,
        "last_modified_time": 1783650000001,
        "fields": {"状态": "推进中"},
    }
    remote = SimpleNamespace(
        app_token="test-base",
        get_record=AsyncMock(side_effect=[source, source, updated]),
        update_record=AsyncMock(return_value={"record_id": source["record_id"]}),
    )
    monkeypatch.setattr(
        plans.feishu_sync,
        "_resolve_runtime",
        AsyncMock(return_value=(remote, "plan-table")),
    )
    path = f"/api/v1/quality/change-action-plans/{plan.id}"
    saved = await client.put(path, json={"status": "推进中"})
    assert saved.status_code == 200
    assert saved.json()["data"]["sync_status"] == "failed"
    assert saved.json()["data"]["status"] == "推进中"
    await db_session.refresh(plan)
    assert plan.pending_feishu_fields == ["status"]
    assert plan.feishu_source_updated_at == datetime.fromtimestamp(1783650000, tz=UTC)

    retried = await client.post(f"{path}/sync-to-feishu")
    assert retried.status_code == 200
    assert retried.json()["data"]["sync_status"] == "synced"
    remote.update_record.assert_awaited_once()
    await db_session.refresh(plan)
    assert plan.pending_feishu_fields == []
    assert plan.feishu_source_updated_at == datetime.fromtimestamp(
        1783650000.001, tz=UTC
    )


@pytest.mark.anyio
async def test_change_plan_retries_queued_fields_after_a_partial_pull(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    mirror_session_factory,
) -> None:
    plan = ChangeActionPlan(
        change_code="BG-PENDING",
        project_name="本地项目",
        related_work="原工作",
        status="未启动",
        feishu_record_id="rec-pending",
        sync_status="synced",
        feishu_source_updated_at=datetime.fromtimestamp(1783650000, tz=UTC),
    )
    db_session.add(plan)
    await db_session.commit()
    plan_id = plan.id
    path = f"/api/v1/quality/change-action-plans/{plan_id}"
    observed = []

    async def inspect_then_timeout(*_args: Any, **_kwargs: Any) -> None:
        async with mirror_session_factory() as observer:
            saved = await observer.get(ChangeActionPlan, plan_id)
            assert saved is not None
            observed.append((saved.status, saved.pending_feishu_fields))
        raise ReadTimeout("synthetic timeout")

    source_before = {
        "record_id": "rec-pending",
        "last_modified_time": 1783650000000,
        "fields": {"状态": "未启动", "涉及工作": "原工作"},
    }
    source_after = {
        **source_before,
        "last_modified_time": 1783650000001,
        "fields": {
            "变更控制号": "BG-PENDING",
            "项目名称": "飞书项目",
            "涉及工作": "飞书工作",
            "状态": "未启动",
            "总负责人": [{"id": "ou_remote", "name": "飞书负责人"}],
        },
    }
    remote = SimpleNamespace(
        app_token="test-base",
        get_record=AsyncMock(return_value=source_before),
        search_records_page=AsyncMock(
            return_value={"items": [source_after], "has_more": False}
        ),
        update_record=AsyncMock(side_effect=inspect_then_timeout),
    )
    monkeypatch.setattr(
        plans.feishu_sync,
        "_resolve_runtime",
        AsyncMock(return_value=(remote, "plan-table")),
    )
    response = await client.put(path, json={"status": "推进中"})
    assert response.status_code == 200
    assert response.json()["data"]["sync_status"] == "failed"
    assert (
        response.json()["data"]["sync_error"]
        == "飞书未确认写入结果，请核对飞书记录后重试"
    )
    assert observed == [("推进中", ["status"])]

    queued = await client.put(path, json={"related_work": "补充工作"})
    assert queued.status_code == 200
    remote.update_record.assert_awaited_once()
    pull_path = "/api/v1/quality/change-action-plans/sync-from-feishu"
    pulled = await client.post(pull_path)
    assert pulled.status_code == 200
    assert pulled.json()["data"] == {
        "synced": 0,
        "failed": 0,
        "skipped_pending": 1,
        "skipped_stale": 0,
    }
    remote.search_records_page.return_value = {
        "items": [source_before],
        "has_more": False,
    }
    stale = await client.post(pull_path)
    assert stale.status_code == 200
    assert stale.json()["data"]["skipped_stale"] == 1

    remote.get_record.return_value = source_after
    remote.update_record.reset_mock(side_effect=True)
    remote.update_record.return_value = {
        "record_id": "rec-pending",
        "last_modified_time": 1783650000002,
        "fields": {"涉及工作": "补充工作", "状态": "推进中"},
    }
    retried = await client.post(f"{path}/sync-to-feishu")
    assert retried.status_code == 200
    result = retried.json()["data"]
    assert result["sync_status"] == "synced"
    assert result["project_name"] == "本地项目"
    assert result["status"] == "推进中"
    assert result["owner_name"] == "飞书负责人"
    remote.update_record.assert_awaited_once_with(
        "plan-table",
        "rec-pending",
        {"涉及工作": "补充工作", "状态": "推进中"},
        user_id_type="open_id",
        retry=False,
    )
    async with mirror_session_factory() as observer:
        applied = await observer.get(ChangeActionPlan, plan_id)
        assert applied is not None and applied.pending_feishu_fields == []


@pytest.mark.anyio
async def test_change_plan_replays_create_then_updates_the_recovered_record(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, mirror_session_factory
) -> None:
    observed = []

    async def inspect_then_timeout(*_args: Any, **kwargs: Any) -> None:
        async with mirror_session_factory() as observer:
            saved = await observer.get(
                ChangeActionPlan, uuid.UUID(kwargs["client_token"])
            )
            assert saved is not None
            observed.append((saved.project_name, saved.feishu_create_fields))
        raise ReadTimeout("synthetic timeout")

    remote = SimpleNamespace(
        app_token="test-base",
        create_record=AsyncMock(side_effect=inspect_then_timeout),
        get_record=AsyncMock(),
        search_records_page=AsyncMock(),
        update_record=AsyncMock(),
    )
    monkeypatch.setattr(
        plans.feishu_sync,
        "_resolve_runtime",
        AsyncMock(return_value=(remote, "plan-table")),
    )
    response = await client.post(
        "/api/v1/quality/change-action-plans",
        json={"change_code": "BG-CREATE-REPLAY", "project_name": "原提交"},
    )
    assert response.status_code == 200
    original = response.json()["data"]
    assert original["sync_status"] == "failed"
    assert observed == [
        ("原提交", {"变更控制号": "BG-CREATE-REPLAY", "项目名称": "原提交"})
    ]
    path = f"/api/v1/quality/change-action-plans/{original['id']}"
    changed = await client.put(path, json={"project_name": "重新编辑"})
    assert changed.status_code == 200
    remote.create_record.assert_awaited_once()

    remote.create_record.side_effect = None
    remote.create_record.return_value = {
        "record_id": "rec-original",
        "last_modified_time": 1783650000000,
        "fields": {"变更控制号": "BG-CREATE-REPLAY", "项目名称": "原提交"},
    }
    remote.get_record.return_value = remote.create_record.return_value
    remote.search_records_page.return_value = {
        "items": [remote.create_record.return_value],
        "has_more": False,
    }
    pulled = await client.post("/api/v1/quality/change-action-plans/sync-from-feishu")
    assert pulled.status_code == 200
    assert pulled.json()["data"]["synced"] == 0
    assert pulled.json()["data"]["skipped_pending"] == 1

    updated = {
        "record_id": "rec-original",
        "last_modified_time": 1783650000001,
        "fields": {"项目名称": "重新编辑"},
    }
    linked_before_update = []

    async def inspect_then_update(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        async with mirror_session_factory() as observer:
            saved = await observer.get(ChangeActionPlan, uuid.UUID(original["id"]))
            assert saved is not None
            linked_before_update.append(
                (
                    saved.feishu_record_id,
                    saved.feishu_create_fields,
                    saved.pending_feishu_fields,
                )
            )
        return updated

    remote.update_record.side_effect = inspect_then_update
    replay = await client.post(f"{path}/sync-to-feishu")
    assert replay.status_code == 200
    data = replay.json()["data"]
    assert (
        remote.create_record.await_args_list[0]
        == remote.create_record.await_args_list[1]
    )
    assert data["sync_status"] == "synced"
    assert data["feishu_record_id"] == "rec-original"
    assert data["project_name"] == "重新编辑"
    assert linked_before_update == [("rec-original", None, ["project_name"])]
    remote.update_record.assert_awaited_once_with(
        "plan-table",
        "rec-original",
        {"项目名称": "重新编辑"},
        user_id_type="open_id",
        retry=False,
    )
    assert [
        call.kwargs["client_token"] for call in remote.create_record.await_args_list
    ] == [original["id"]] * 2
    assert all(
        call.kwargs["retry"] is False for call in remote.create_record.await_args_list
    )


@pytest.mark.anyio
async def test_change_plan_create_conflict_keeps_the_original_destination_and_request(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    create = AsyncMock(
        side_effect=[ReadTimeout("timeout"), FeishuApiError(1255006, "private detail")]
    )
    remote = SimpleNamespace(app_token="test-base", create_record=create)
    runtime = AsyncMock(return_value=(remote, "original-table"))
    monkeypatch.setattr(plans.feishu_sync, "_resolve_runtime", runtime)
    base = "/api/v1/quality/change-action-plans"
    first = await client.post(
        base, json={"change_code": "BG-CONFLICT", "project_name": "计划"}
    )
    assert first.status_code == 200
    plan = first.json()["data"]
    assert plan["sync_status"] == "failed"
    path = f"{base}/{plan['id']}/sync-to-feishu"

    runtime.return_value = (remote, "other-table")
    switched = await client.post(path)
    assert switched.status_code == 200
    assert "飞书表来源已变更" in switched.json()["data"]["sync_error"]
    create.assert_awaited_once()

    runtime.return_value = (remote, "original-table")
    retried = await client.post(path)
    assert retried.status_code == 200
    data = retried.json()["data"]
    assert data["feishu_record_id"] is None
    assert data["sync_status"] == "failed"
    assert data["sync_error"] == "飞书未返回已提交记录的标识，请核对原始新建结果"
    assert create.await_args_list[0] == create.await_args_list[1]

    monkeypatch.setattr(plans, "record_audit_log", AsyncMock())
    deleted = await client.delete(f"{base}/{plan['id']}")
    assert deleted.status_code == 200
    assert deleted.json()["data"] == {"success": True, "feishu_status": "unknown"}


@pytest.mark.anyio
async def test_change_plan_does_not_guess_a_legacy_create_request(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = ChangeActionPlan(
        change_code="BG-LEGACY",
        project_name="历史计划",
        sync_status="failed",
        sync_error="old upstream detail",
    )
    db_session.add(plan)
    await db_session.commit()
    remote = SimpleNamespace(app_token="test-base", create_record=AsyncMock())
    monkeypatch.setattr(
        plans.feishu_sync,
        "_resolve_runtime",
        AsyncMock(return_value=(remote, "plan-table")),
    )

    retried = await client.post(
        f"/api/v1/quality/change-action-plans/{plan.id}/sync-to-feishu"
    )
    assert retried.status_code == 200
    data = retried.json()["data"]
    assert data["sync_status"] == "failed"
    assert data["sync_error"] == "缺少历史新建请求，请先核对飞书记录并拉取"
    remote.create_record.assert_not_awaited()


@pytest.mark.anyio
async def test_change_plan_create_rechecks_acknowledged_id_without_a_second_post(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    fields = {"变更控制号": "BG-ACK", "项目名称": "计划"}
    create = AsyncMock(return_value={"record_id": "rec-ack"})
    read = AsyncMock(
        side_effect=[
            ReadTimeout("timeout"),
            {
                "record_id": "rec-ack",
                "fields": fields,
                "last_modified_time": 1783650000000,
            },
        ]
    )
    remote = SimpleNamespace(
        app_token="test-base", create_record=create, get_record=read
    )
    monkeypatch.setattr(
        plans.feishu_sync,
        "_resolve_runtime",
        AsyncMock(return_value=(remote, "plan-table")),
    )
    base = "/api/v1/quality/change-action-plans"
    first = await client.post(
        base, json={"change_code": "BG-ACK", "project_name": "计划"}
    )
    assert first.status_code == 200
    plan = first.json()["data"]
    assert plan["feishu_record_id"] == "rec-ack"
    assert plan["sync_status"] == "failed"

    retried = await client.post(f"{base}/{plan['id']}/sync-to-feishu")
    assert retried.status_code == 200
    assert retried.json()["data"]["sync_status"] == "synced"
    assert read.await_count == 2
    create.assert_awaited_once()


@pytest.mark.anyio
async def test_change_action_plan_sync_failure_marks_failed(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _raise(self: Any, db: Any, plan: Any, **_kwargs: Any) -> Any:  # noqa: ANN001
        raise RuntimeError("feishu unavailable")

    monkeypatch.setattr(
        "app.modules.quality.service.change_action_plan.ChangeActionPlanFeishuSync.upsert_record",
        _raise,
    )

    response = await client.post(
        "/api/v1/quality/change-action-plans",
        json={
            "change_code": "BG-PLAN-003",
            "project_name": "清洁验证",
        },
    )

    assert response.status_code == 200
    assert response.json()["data"]["sync_status"] == "failed"
    assert (
        response.json()["data"]["sync_error"]
        == "飞书未确认写入结果，请核对飞书记录后重试"
    )


@pytest.mark.anyio
async def test_change_action_plan_rejected_people_are_not_dropped_on_retry(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    remote = SimpleNamespace(
        app_token="test-base",
        create_record=AsyncMock(side_effect=FeishuApiError(1254066, "provider detail")),
    )
    monkeypatch.setattr(
        plans.feishu_sync,
        "_resolve_runtime",
        AsyncMock(return_value=(remote, "plan-table")),
    )
    monkeypatch.setattr(
        plans, "_build_user_field", AsyncMock(return_value=[{"id": "ou_wrong_app_id"}])
    )

    response = await client.post(
        "/api/v1/quality/change-action-plans",
        json={
            "change_code": "BG-PLAN-003-RETRY",
            "project_name": "同步重试测试",
            "owner_name": "张起智",
            "owner_user_id": "ou_wrong_app_id",
        },
    )

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["sync_status"] == "failed"
    assert data["feishu_record_id"] is None
    assert data["owner_user_id"] == "ou_wrong_app_id"
    assert data["sync_error"] == "飞书拒绝人员字段，请核对所选人员后重试"
    remote.create_record.assert_awaited_once()
    assert remote.create_record.await_args.args[1]["总负责人"] == [
        {"id": "ou_wrong_app_id"}
    ]
    assert remote.create_record.await_args.kwargs["retry"] is False


@pytest.mark.anyio
async def test_change_action_plan_person_options_search_returns_open_ids(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fake_get_all_users() -> Any:  # noqa: ANN001
        return [
            {
                "name": "张起智",
                "open_id": "ou_owner_001",
                "user_id": "u_owner_001",
                "mobile": "13927666434",
                "email": "zhang@example.com",
                "job_title": "质量经理",
            },
            {
                "name": "李四",
                "open_id": "ou_owner_002",
                "user_id": "u_owner_002",
                "mobile": "13800000000",
                "email": "li@example.com",
                "job_title": "主任",
            },
        ]

    monkeypatch.setattr(
        "app.modules.quality.service.change_action_plan.get_all_users",
        _fake_get_all_users,
    )

    response = await client.get(
        "/api/v1/quality/change-action-plans/person-options",
        params={"keyword": "张起", "limit": 10},
    )

    assert response.status_code == 200
    assert response.json()["data"] == [
        {
            "open_id": "ou_owner_001",
            "name": "张起智",
            "user_id": "u_owner_001",
            "mobile": "13927666434",
            "email": "zhang@example.com",
            "job_title": "质量经理",
        }
    ]


@pytest.mark.anyio
async def test_change_action_plan_person_options_matches_pinyin_en_name(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fake_get_all_users() -> Any:  # noqa: ANN001
        return [
            {
                "name": "甄宁宁",
                "en_name": "ZhenNingNing",
                "open_id": "ou_pinyin_001",
                "user_id": "u_pinyin_001",
                "mobile": "",
                "email": "",
                "job_title": "质量专员",
            },
            {
                "name": "陈平",
                "en_name": "ChenPing",
                "open_id": "ou_pinyin_002",
                "user_id": "u_pinyin_002",
                "mobile": "",
                "email": "",
                "job_title": "",
            },
        ]

    monkeypatch.setattr(
        "app.modules.quality.service.change_action_plan.get_all_users",
        _fake_get_all_users,
    )

    response = await client.get(
        "/api/v1/quality/change-action-plans/person-options",
        params={"keyword": "zhen", "limit": 10},
    )

    assert response.status_code == 200
    assert [item["open_id"] for item in response.json()["data"]] == [
        "ou_pinyin_001"
    ]


@pytest.mark.anyio
async def test_change_action_plan_update_rejects_person_field_edits_for_existing_plan(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fake_upsert(_db: Any, plan: Any, **_kwargs: Any) -> Any:
        return "rec_existing_plan"

    monkeypatch.setattr(
        "app.modules.quality.service.change_action_plan.feishu_sync.upsert_record",
        _fake_upsert,
    )

    create_response = await client.post(
        "/api/v1/quality/change-action-plans",
        json={
            "change_code": "BG-FEISHU-SOURCE-001",
            "project_name": "人员来源锁定测试",
            "owner_name": "张起智",
            "owner_user_id": "ou_owner_001",
        },
    )
    assert create_response.status_code == 200
    plan_id = create_response.json()["data"]["id"]

    update_response = await client.put(
        f"/api/v1/quality/change-action-plans/{plan_id}",
        json={"owner_name": "李四"},
    )

    assert update_response.status_code == 400
    assert "请在飞书多维表中维护" in update_response.text


@pytest.mark.anyio
async def test_change_action_plan_update_allows_non_person_fields(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fake_upsert(_db: Any, plan: Any, **_kwargs: Any) -> Any:
        return "rec_non_person_update"

    monkeypatch.setattr(
        "app.modules.quality.service.change_action_plan.feishu_sync.upsert_record",
        _fake_upsert,
    )

    create_response = await client.post(
        "/api/v1/quality/change-action-plans",
        json={
            "change_code": "BG-FEISHU-SOURCE-002",
            "project_name": "非人员字段更新测试",
        },
    )
    assert create_response.status_code == 200
    plan_id = create_response.json()["data"]["id"]

    update_response = await client.put(
        f"/api/v1/quality/change-action-plans/{plan_id}",
        json={
            "status": "推进中",
            "deadline_date": date(2026, 7, 20).isoformat(),
        },
    )

    assert update_response.status_code == 200
    assert update_response.json()["data"]["status"] == "推进中"


@pytest.mark.anyio
async def test_sync_from_feishu_overwrites_owner_fields_for_existing_plan(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fake_upsert(_db: Any, plan: Any, **_kwargs: Any) -> Any:
        return "rec_sync_back_001"

    async def _fake_search_records(_db: Any) -> Any:  # noqa: ANN001
        return "test-source", [
            {
                "record_id": "rec_sync_back_001",
                "fields": {
                    "变更控制号": "BG-FEISHU-SOURCE-003",
                    "项目名称": "飞书回写负责人测试",
                    "涉及工作": "更新负责人与总监",
                    "总负责人": [{"name": "张起智", "id": "ou_new_owner"}],
                    "部门总监": [{"name": "王经理", "id": "ou_new_director"}],
                    "状态": "推进中",
                },
            }
        ]

    monkeypatch.setattr(
        "app.modules.quality.service.change_action_plan.feishu_sync.upsert_record",
        _fake_upsert,
    )
    monkeypatch.setattr(
        "app.modules.quality.service.change_action_plan.feishu_sync.search_records",
        _fake_search_records,
    )

    create_response = await client.post(
        "/api/v1/quality/change-action-plans",
        json={
            "change_code": "BG-FEISHU-SOURCE-003",
            "project_name": "飞书回写负责人测试",
            "related_work": "更新负责人与总监",
            "owner_name": "旧负责人",
            "owner_user_id": "ou_old_owner",
        },
    )
    assert create_response.status_code == 200

    sync_response = await client.post(
        "/api/v1/quality/change-action-plans/sync-from-feishu"
    )
    assert sync_response.status_code == 200
    assert sync_response.json()["data"]["synced"] == 1

    list_response = await client.get(
        "/api/v1/quality/change-action-plans",
        params={"change_code": "BG-FEISHU-SOURCE-003"},
    )
    assert list_response.status_code == 200
    item = list_response.json()["data"][0]
    assert item["owner_name"] == "张起智"
    assert item["owner_user_id"] == "ou_new_owner"
    assert item["director_name"] == "王经理"
    assert item["director_user_id"] == "ou_new_director"


@pytest.mark.anyio
async def test_sync_from_feishu_creates_plan_from_production_shaped_record(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """空表全量拉取走 create 路径：人员字段带 avatar_url、日期为毫秒时间戳时同步成功。

    回归背景：同步 payload 曾写入模型不存在的 owner_avatar_url/director_avatar_url，
    ChangeActionPlan(**payload) 对每条记录抛 TypeError，生产 94 条全部失败。
    同时覆盖：缺「变更控制号/项目名称」的飞书记录不再跳过，按空值入库保证台账全量可见。
    """

    async def _fake_search_records(_db: Any) -> Any:  # noqa: ANN001
        return "test-source", [
            {
                "record_id": "rec_create_001",
                "fields": {
                    "变更控制号": [{"text": "BG-2601004", "type": "text"}],
                    "项目名称": [{"text": "修订检验规程", "type": "text"}],
                    "涉及工作": [{"text": "跟踪残留溶剂检测", "type": "text"}],
                    "总负责人": [
                        {
                            "name": "李文昊",
                            "id": "on_45aff2627b8d",
                            "avatar_url": "https://example.feishucdn.com/a.jpeg",
                        }
                    ],
                    "部门负责人": [
                        {
                            "name": "王经理",
                            "id": "on_director_001",
                            "avatar_url": "https://example.feishucdn.com/d.jpeg",
                        }
                    ],
                    "项目截止时间": 1773504000000,
                    "状态": "已完成",
                    "未完成是否延期": "否",
                    "延期后的日期": None,
                },
            },
            {
                "record_id": "rec_create_002",
                "fields": {
                    "涉及工作": [{"text": "待补录控制号的记录", "type": "text"}],
                    "状态": "推进中",
                },
            },
        ]

    monkeypatch.setattr(
        "app.modules.quality.service.change_action_plan.feishu_sync.search_records",
        _fake_search_records,
    )

    sync_response = await client.post(
        "/api/v1/quality/change-action-plans/sync-from-feishu"
    )
    assert sync_response.status_code == 200
    assert sync_response.json()["data"]["synced"] == 2
    assert sync_response.json()["data"]["failed"] == 0

    list_response = await client.get(
        "/api/v1/quality/change-action-plans",
        params={"change_code": "BG-2601004"},
    )
    assert list_response.status_code == 200
    items = list_response.json()["data"]
    assert len(items) == 1
    item = items[0]
    assert item["project_name"] == "修订检验规程"
    assert item["related_work"] == "跟踪残留溶剂检测"
    assert item["owner_name"] == "李文昊"
    assert item["owner_user_id"] == "on_45aff2627b8d"
    assert item["owner_avatar_url"] == "https://example.feishucdn.com/a.jpeg"
    assert item["director_name"] == "王经理"
    assert item["director_user_id"] == "on_director_001"
    assert item["director_avatar_url"] == "https://example.feishucdn.com/d.jpeg"
    assert item["status"] == "已完成"
    # 多维表时区为 Asia/Shanghai，1773504000000 = 上海 2026-03-15 00:00
    assert item["deadline_date"] == "2026-03-15"

    # 缺必填字段的记录不再被跳过：可按涉及工作检索到（空值序列化为 None，页面显示 -）
    missing_response = await client.get(
        "/api/v1/quality/change-action-plans",
        params={"related_work": "待补录控制号的记录"},
    )
    assert missing_response.status_code == 200
    missing_items = missing_response.json()["data"]
    assert len(missing_items) == 1
    assert missing_items[0]["change_code"] is None
    assert missing_items[0]["project_name"] is None
    assert missing_items[0]["status"] == "推进中"


@pytest.mark.anyio
async def test_sync_from_feishu_isolates_per_record_failures(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """单条记录落库失败只回滚自身：不污染 session，后续记录继续同步。

    回归背景：同步循环曾缺少逐条 rollback，一条 flush 报错后 session 中毒，
    其余记录全部以 PendingRollbackError 连带失败。
    """

    async def _fake_search_records(_db: Any) -> Any:  # noqa: ANN001
        return "test-source", [
            {
                "record_id": "rec_too_long",
                "fields": {
                    "变更控制号": [{"text": "BG-TOO-LONG", "type": "text"}],
                    # 项目名称列 String(255)，超长触发真实数据库错误
                    "项目名称": [{"text": "长" * 300, "type": "text"}],
                },
            },
            {
                "record_id": "rec_ok_after_failure",
                "fields": {
                    "变更控制号": [{"text": "BG-AFTER-FAIL", "type": "text"}],
                    "项目名称": [{"text": "回滚后的正常记录", "type": "text"}],
                },
            },
        ]

    monkeypatch.setattr(
        "app.modules.quality.service.change_action_plan.feishu_sync.search_records",
        _fake_search_records,
    )

    sync_response = await client.post(
        "/api/v1/quality/change-action-plans/sync-from-feishu"
    )
    assert sync_response.status_code == 200
    assert sync_response.json()["data"] == {
        "synced": 1,
        "failed": 1,
        "skipped_pending": 0,
        "skipped_stale": 0,
    }

    list_response = await client.get(
        "/api/v1/quality/change-action-plans",
        params={"change_code": "BG-AFTER-FAIL"},
    )
    assert list_response.status_code == 200
    items = list_response.json()["data"]
    assert len(items) == 1
    assert items[0]["project_name"] == "回滚后的正常记录"


@pytest.mark.anyio
async def test_change_action_plan_due_status_buckets(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    """仪表盘逾期/临期明细：有效截止日（延期后优先）、已完成排除、窗口筛选、与统计同源。"""
    today = datetime.now(UTC).date()

    async def _seed(
        code: str,
        *,
        deadline: date | None = None,
        delayed: date | None = None,
        status: str | None = None,
        confirmed: bool = False,
    ) -> None:
        payload: dict[str, Any] = {
            "change_code": code,
            "project_name": f"{code} 项目",
            "deadline_date": deadline,
            "delayed_deadline_date": delayed,
            "status": status,
        }
        if confirmed:
            payload["reminder_confirmed_at"] = datetime.now(UTC)
        await repository.create_change_action_plan(db_session, payload)

    await _seed("BG-DUE-001", deadline=today - timedelta(days=1), status="推进中")
    await _seed("BG-DUE-002", deadline=today + timedelta(days=5))
    await _seed("BG-DUE-003", deadline=today - timedelta(days=2), status="已完成")
    await _seed(
        "BG-DUE-004",
        deadline=today - timedelta(days=10),
        delayed=today + timedelta(days=1),
        status="推进中",
    )
    await _seed("BG-DUE-005", status="推进中")
    await _seed(
        "BG-DUE-006",
        deadline=today - timedelta(days=3),
        status="推进中",
        confirmed=True,
    )
    await db_session.commit()

    response = await client.get(
        "/api/v1/quality/change-action-plans/due-status",
        params={"lead_days": 10},
    )
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["lead_days"] == 10
    assert data["total_count"] == 6
    assert data["confirmed_count"] == 1
    # 已完成(BG-DUE-003)与无截止日(BG-DUE-005)不进任何桶
    assert [item["change_code"] for item in data["overdue"]] == [
        "BG-DUE-006",
        "BG-DUE-001",
    ]
    assert data["overdue"][0]["days_offset"] == -3
    # BG-DUE-004 原截止日已过但延期到明天 → 按延期后日期进临期桶
    assert [item["change_code"] for item in data["due_soon"]] == [
        "BG-DUE-004",
        "BG-DUE-002",
    ]

    narrow = await client.get(
        "/api/v1/quality/change-action-plans/due-status",
        params={"lead_days": 2},
    )
    assert narrow.status_code == 200
    narrow_data = narrow.json()["data"]
    assert [item["change_code"] for item in narrow_data["due_soon"]] == ["BG-DUE-004"]
    assert len(narrow_data["overdue"]) == 2

    # 仪表盘统计的变更计划指标与 due-status 同源（真实计划表口径）
    stats = await client.get("/api/v1/quality/statistics/changes")
    assert stats.status_code == 200
    stats_data = stats.json()["data"]
    assert stats_data["actionPlanTotal"] == 6
    assert stats_data["actionPlanOverdue"] == 2
    assert stats_data["actionPlanConfirmed"] == 1


@pytest.mark.anyio
async def test_change_action_plan_reminder_api_flow(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fake_send(plan: Any, **kwargs: Any) -> Any:  # noqa: ANN001
        return "om_reminder_001"

    async def _fake_patch(plan: Any) -> Any:  # noqa: ANN001
        return None

    monkeypatch.setattr(
        "app.modules.quality.service.change_action_plan._send_reminder_card",
        _fake_send,
    )
    monkeypatch.setattr(
        "app.modules.quality.service.change_action_plan._patch_confirmation_card",
        _fake_patch,
    )

    create_response = await client.post(
        "/api/v1/quality/change-action-plans",
        json={
            "change_code": "BG-PLAN-004",
            "project_name": "标签模板修订",
            "owner_name": "王五",
            "owner_user_id": "ou_test_owner",
            "deadline_date": date(2026, 7, 3).isoformat(),
        },
    )
    assert create_response.status_code == 200
    plan_id = create_response.json()["data"]["id"]

    remind_response = await client.post(
        f"/api/v1/quality/change-action-plans/{plan_id}/reminders/send"
    )
    assert remind_response.status_code == 200
    assert remind_response.json()["data"]["reminder_status"] == "reminded"
    assert remind_response.json()["data"]["reminder_message_id"] == "om_reminder_001"

    confirm_response = await client.post(
        f"/api/v1/quality/change-action-plans/{plan_id}/reminders/confirm",
        params={"confirmed_by": "飞书按钮确认"},
    )
    assert confirm_response.status_code == 200
    assert confirm_response.json()["data"]["success"] is True
    assert confirm_response.json()["data"]["reminder_status"] == "confirmed"
    assert confirm_response.json()["data"]["reminder_confirmed_by"] == "飞书按钮确认"


@pytest.mark.anyio
async def test_change_action_plan_due_status_partitions(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    """到期状态按有效截止日划分：逾期/临期计入，已完成与无截止日不计入。"""
    from app.modules.quality.models.change_action_plan import ChangeActionPlan

    change = ChangeControl(
        id=uuid.uuid4(),
        change_code="BG-DUE-001",
        applicant_department="质量部",
    )
    db_session.add(change)
    await db_session.commit()

    today = datetime.now(UTC).date()

    def _plan(**overrides: Any) -> ChangeActionPlan:
        base: dict[str, Any] = {
            "id": uuid.uuid4(),
            "change_id": change.id,
            "change_code": "BG-DUE-001",
            "project_name": "到期状态划分计划",
            "owner_name": "王五",
            "status": "进行中",
        }
        base.update(overrides)
        return ChangeActionPlan(**base)

    db_session.add_all(
        [
            # 已逾期三天
            _plan(deadline_date=today - timedelta(days=3)),
            # 原截止日很远，延期后落入临期窗口（延期日期优先）
            _plan(
                deadline_date=today + timedelta(days=200),
                delayed_deadline_date=today + timedelta(days=2),
            ),
            # 已完成，不计入逾期/临期
            _plan(deadline_date=today + timedelta(days=3), status="已完成"),
            # 无有效截止日，跳过
            _plan(deadline_date=None),
            # 临期且已确认，计入临期并计入 confirmed_count
            _plan(
                deadline_date=today + timedelta(days=1),
                reminder_confirmed_at=datetime.now(UTC),
            ),
        ]
    )
    await db_session.commit()

    response = await client.get(
        "/api/v1/quality/change-action-plans/due-status",
        params={"lead_days": 7},
    )
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["lead_days"] == 7
    assert [entry["days_offset"] for entry in data["overdue"]] == [-3]
    assert sorted(entry["days_offset"] for entry in data["due_soon"]) == [1, 2]
    assert data["confirmed_count"] == 1


@pytest.mark.anyio
async def test_sync_changes_from_feishu_endpoint_returns_summary(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.quality.service import quality_feishu_pages
    from app.platform.identity.data_scope import current_page_key

    current_page_key.set(None)
    monkeypatch.setattr(
        quality_feishu_pages,
        "sync_changes_from_feishu",
        AsyncMock(return_value={"synced": 2, "failed": 0}),
    )

    response = await client.post(
        "/api/v1/quality/changes/sync-from-feishu",
        params={"change_type": "technical"},
    )
    assert response.status_code == 200
    assert response.json()["data"] == {"synced": 2, "failed": 0}
    quality_feishu_pages.sync_changes_from_feishu.assert_awaited_once()


@pytest.mark.anyio
async def test_delete_commits_local_plan_before_feishu_and_skips_deleted_id_on_pull(
    client: AsyncClient,
    db_session: AsyncSession,
    mirror_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    actor = await app.dependency_overrides[get_current_user]()
    actor.username = f"plan-delete-{actor.id.hex}"
    db_session.add(actor)
    parent = ChangeControl(
        change_code="BG-DELETE", applicant_department="质量部", change_type="technical"
    )
    db_session.add(parent)
    await db_session.flush()
    plan = ChangeActionPlan(
        change_id=parent.id,
        change_code=parent.change_code,
        project_name="计划",
        feishu_record_id="rec-deleted-plan",
    )
    db_session.add(plan)
    await db_session.commit()
    plan_id = plan.id
    actor_id = actor.id

    async def delete_remote(table_id: str, record_id: str, *, retry: bool) -> None:
        assert (table_id, record_id, retry) == ("plan-table", "rec-deleted-plan", False)
        async with mirror_session_factory() as observer:
            saved = await observer.get(ChangeActionPlan, plan_id, with_for_update=True)
            assert saved is not None and saved.is_deleted
            assert saved.updated_by == actor_id
            audit_actions = await observer.scalars(
                select(AuditLog.action).where(AuditLog.user_id == actor_id)
            )
            assert {
                "change_action_plan_deleted",
                "feishu_record_delete_requested",
            } <= set(audit_actions)
        raise ReadTimeout("private provider error")

    remote = AsyncMock(side_effect=delete_remote)
    monkeypatch.setattr(
        plans.feishu_sync,
        "_resolve_runtime",
        AsyncMock(return_value=(SimpleNamespace(delete_record=remote), "plan-table")),
    )
    pull_fields = {"变更控制号": parent.change_code, "项目名称": "计划"}
    monkeypatch.setattr(
        plans.feishu_sync,
        "search_records",
        AsyncMock(
            return_value=(
                "test-source",
                [
                    {"record_id": "rec-deleted-plan", "fields": pull_fields},
                    {"record_id": "rec-independent-plan", "fields": pull_fields},
                    {"record_id": "rec-second-independent-plan", "fields": pull_fields},
                ],
            )
        ),
    )
    try:
        response = await client.delete(f"/api/v1/quality/change-action-plans/{plan_id}")
        assert response.status_code == 200
        assert response.json()["data"] == {"success": True, "feishu_status": "unknown"}
        remote.assert_awaited_once()
        outcome = await db_session.scalar(
            select(AuditLog.new_value).where(
                AuditLog.user_id == actor_id,
                AuditLog.action == "feishu_record_delete_result",
            )
        )
        assert outcome == {"status": "unknown", "error_type": "ReadTimeout"}

        pulled = await client.post(
            "/api/v1/quality/change-action-plans/sync-from-feishu"
        )
        assert pulled.status_code == 200
        assert pulled.json()["data"] == {
            "synced": 2,
            "failed": 0,
            "skipped_pending": 0,
            "skipped_stale": 0,
        }

        async with mirror_session_factory() as observer:
            rows = list(
                await observer.scalars(
                    select(ChangeActionPlan).where(
                        ChangeActionPlan.change_code == "BG-DELETE"
                    )
                )
            )
            assert {row.feishu_record_id: row.is_deleted for row in rows} == {
                "rec-deleted-plan": True,
                "rec-independent-plan": False,
                "rec-second-independent-plan": False,
            }
    finally:
        await db_session.execute(
            delete(ChangeActionPlan).where(ChangeActionPlan.change_id == parent.id)
        )
        await db_session.execute(delete(AuditLog).where(AuditLog.user_id == actor_id))
        await db_session.delete(actor)
        await db_session.commit()


@pytest.mark.anyio
async def test_delete_does_not_attempt_feishu_if_local_commit_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = SimpleNamespace(commit=AsyncMock(side_effect=RuntimeError("commit refused")))
    plan = SimpleNamespace(
        feishu_record_id="rec-linked", feishu_source_key=None, feishu_create_fields=None
    )
    remote = AsyncMock()
    monkeypatch.setattr(plans, "_get_plan_for_update", AsyncMock(return_value=plan))
    monkeypatch.setattr(plans.repository, "delete_change_action_plan", AsyncMock())
    monkeypatch.setattr(plans, "record_audit_log", AsyncMock())
    monkeypatch.setattr(plans.feishu_sync, "delete_record", remote)

    with pytest.raises(RuntimeError, match="commit refused"):
        await plans.delete_change_action_plan_record(db, uuid.uuid4())

    remote.assert_not_awaited()


@pytest.mark.anyio
async def test_sync_change_action_plans_rollback_failure_is_swallowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """单条入库失败且回滚也失败时，整体同步不被中断（failed 计数）。"""
    from types import SimpleNamespace

    from app.modules.quality.service import change_action_plan as caps

    session = SimpleNamespace(
        rollback=AsyncMock(side_effect=RuntimeError("rollback boom")),
        commit=AsyncMock(),
    )

    async def _records(db: Any) -> Any:
        return "test-source", [
            {
                "record_id": "rec-rollback-1",
                "fields": {"变更控制号": "BG-RB-1", "项目名称": "回滚分支计划"},
            }
        ]

    async def _raise(db: Any, payload: Any) -> Any:
        raise RuntimeError("insert boom")

    monkeypatch.setattr(caps.feishu_sync, "search_records", _records)
    monkeypatch.setattr(
        caps.repository,
        "has_unconfirmed_change_plan_creation",
        AsyncMock(return_value=False),
    )
    monkeypatch.setattr(caps.repository, "create_change_action_plan", _raise)

    result = await caps.sync_change_action_plans_from_feishu(session, "system")

    assert (result.synced, result.failed) == (0, 1)
    session.rollback.assert_awaited_once()
