from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.exceptions import AppException
from app.shared import sync_control as ctl
from app.shared.feishu_sync_status import FeishuSyncSource, SyncChange


def test_archive_outcome_is_a_safe_success_detail():
    log = ctl.Log()
    ctl.record_result(log, {"archive_status": "unchanged", "row_count": 12})
    assert log.success and log.rows == 12 and log.detail == "排产内容无变化，未重复存档"
    ctl.record_result(log, {"archive_status": "private"})
    assert log.success and log.detail is None
    ctl.record_result(log, {"error": "failed", "archive_status": "archived"})
    assert not log.success and log.detail != "排产已更新，已生成新存档"


def source(**values):
    return FeishuSyncSource(
        category="测试",
        code="A",
        name="A",
        cadence="",
        state="configured",
        automatic=True,
        minutes=10,
        **values,
    )


@pytest.mark.parametrize(
    "values",
    [
        {},
        {"enabled": 1},
        {"minutes": 6},
        {"daily_at": "24:00"},
        {"daily_at": "12:60"},
        {"minutes": 5, "daily_at": "13:00"},
        {"other": True},
    ],
)
def test_sync_request(values):
    with pytest.raises(ValidationError):
        SyncChange.model_validate(values)


def test_daily_beijing_rollover_and_counts():
    now = datetime(2026, 12, 15, 0, 0, tzinfo=UTC)
    assert ctl.next_run(now, None, "08:00") == now + timedelta(days=1)
    assert ctl.next_run(now, None, "08:15") == now + timedelta(minutes=15)
    assert ctl.next_run(now, 60, None) == now + timedelta(hours=1)
    assert ctl.next_run(now, None, None) is None
    assert ctl.summarize({"x": {"created": 2, "updated": 1}, "y": {"rows": 8}}) == (
        11,
        None,
    )
    assert ctl.summarize({"x": {"error": "WrongTableId private"}})[1].startswith(
        "找不到数据表"
    )
    assert ctl.summarize({"success": False, "message": "timeout private"})[
        1
    ].startswith("飞书请求超时")
    assert ctl.summarize(None) == (None, None)


@pytest.mark.asyncio
async def test_policy_history_disabled_manual_due_and_failure(db_session, monkeypatch):
    db = db_session
    key = f"production:test:{uuid4()}"
    sessions = async_sessionmaker(
        bind=await db.connection(),
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    monkeypatch.setattr(ctl, "async_session_factory", sessions)
    assert await ctl.allowed_event(db, key)
    async with ctl.executing(key, ctl.DEFAULT) as log:
        assert log
        ctl.record_result(log, {"count": 3})
    await ctl.change(db, key, source(), SyncChange(enabled=False))
    assert not await ctl.allowed_event(db, key)
    for mode in (ctl.DEFAULT, ctl.CUSTOM, ctl.EVENT, ctl.FULL):
        async with ctl.executing(key, mode) as log:
            assert log is None
    async with ctl.executing(key, ctl.MANUAL) as log:
        assert log
        ctl.record_result(log, {"rows": 4})
    row = source()
    await ctl.enrich(db, {key: row})
    assert not row.automatic and row.cadence == "手动"
    assert row.history[0].rows == 4 and row.history[1].label == ctl.EDIT
    await ctl.change(db, key, row, SyncChange(daily_at="09:00"))
    policy = await db.get(ctl.Policy, key)
    assert not policy.enabled and not policy.next_due and policy.minutes is None
    await ctl.change(db, key, row, SyncChange(enabled=True))
    assert policy.next_due.astimezone(ctl.LOCAL).hour == 9
    await ctl.change(db, key, row, SyncChange(minutes=30))
    assert policy.daily_at is None and policy.minutes == 30
    assert key not in await ctl.due(db, "production")
    policy.next_due = datetime.now(UTC) - timedelta(seconds=1)
    await db.flush()
    assert key in await ctl.due(db, "production")
    assert key not in await ctl.due(db, "equipment")
    with pytest.raises(AppException):
        async with ctl.executing(key, ctl.CUSTOM) as log:
            assert log
            raise AppException(422, "表头 private")
    await db.refresh(policy)
    assert policy.next_due > datetime.now(UTC)
    async with ctl.executing(key, ctl.CUSTOM) as log:
        assert log is None
    row = source()
    await ctl.enrich(db, {key: row})
    assert row.state == "failed" and "表头" in row.issue
    assert "private" not in row.model_dump_json()
    assert row.minutes == 30 and row.automatic
    ctl.log_change(db, key, "重新保存来源")
    await db.flush()
    refreshed = source()
    await ctl.enrich(db, {key: refreshed})
    assert refreshed.state == "configured" and not refreshed.issue
    assert refreshed.history[1].result == "failed"
    row.state = "missing"
    await ctl.enrich(db, {key: row})
    assert not row.automatic and row.next_due is None
    with pytest.raises(AppException) as unavailable:
        await ctl.change(db, key, row, SyncChange(enabled=True))
    assert unavailable.value.status_code == 409
    with pytest.raises(AppException) as untimed:
        await ctl.change(db, key, source(event_only=True), SyncChange(minutes=5))
    assert untimed.value.status_code == 422


@pytest.mark.asyncio
async def test_commit_failure_overrides_archive_success(db_session, monkeypatch):
    key = f"production:test:{uuid4()}"
    sessions = async_sessionmaker(
        bind=await db_session.connection(),
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    monkeypatch.setattr(ctl, "async_session_factory", sessions)
    with pytest.raises(TimeoutError):
        async with ctl.executing(key, ctl.MANUAL) as log:
            assert log
            ctl.record_result(log, {"archive_status": "recovered"})
            raise TimeoutError()
    row = source()
    await ctl.enrich(db_session, {key: row})
    assert row.state == "failed" and "超时" in row.issue
    assert "已补齐" not in row.model_dump_json()


@pytest.mark.asyncio
async def test_concurrent_source_lock(db_session):
    key = f"equipment:test:{uuid4()}"
    await db_session.scalar(
        select(func.pg_advisory_xact_lock(func.hashtextextended("source:" + key, 0)))
    )
    with pytest.raises(AppException) as busy:
        async with ctl.executing(key, ctl.MANUAL):
            pytest.fail("manual sync must not overlap")
    assert busy.value.status_code == 409
    async with ctl.executing(key, ctl.CUSTOM) as log:
        assert log is None
