"""离职管理 飞书同步 回归测试。

覆盖三个曾出问题的点：
1. 读取字段名对齐飞书离职表真实名称（域账户 / 职位/岗位），不再读成空。
2. 在职状态按飞书在职状态推导：在职状态=离职 → 本地在职状态=离职。
3. 空值不覆盖本地已有值（避免清掉本地手动维护的在职/域账号/职务）。
"""

from __future__ import annotations

from datetime import date
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.hr.feishu.bitable import BitableClient, feishu_table_key
from app.modules.hr.models import (
    HrFeishuEntitySetting,
    OffboardingOrigin,
    OffboardingRecord,
)
from app.modules.hr.service import (
    OffboardingRecordService,
)

OFFBOARDING_SOURCE = feishu_table_key("test_app_token", "tbl_off")

# 模拟飞书离职表原始记录（字段名与真实表一致）
RAW_RECORDS = [
    {
        "record_id": "rec_departed",
        "fields": {
            "姓名": "张三",
            "工号": 1001,
            "域账户": "zhangsan",
            "职位/岗位": "工程师",
            "职级": "P3",
            "在职状态": "离职",
            "最后工作日": 1700000000000,
            "离职原因": "正常离职",
            "离职类型": "正常离职",
            "一级部门": "生产管理部",
            "二级部门": "生产管理",
        },
    },
    {
        # 在职状态为空：不应覆盖本地已有交接/在职状态
        "record_id": "rec_empty",
        "fields": {
            "姓名": "李四",
            "工号": 1002,
            "在职状态": "",
            "最后工作日": "2023-01-01",
        },
    },
]


@pytest.mark.asyncio
async def test_offboarding_does_not_send_materials_inside_create(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.hr.feishu import notification
    from app.modules.hr.models import Employee
    from app.modules.hr.schemas import OffboardingRecordCreate

    employee = Employee(
        employee_number="801029",
        name="通知测试",
        department="生产部",
        position="操作员",
        hire_date=date(2020, 1, 1),
        status="在职",
        feishu_open_id="ou_test_notice",
    )
    db_session.add(employee)
    await db_session.flush()
    failed = AsyncMock(return_value=False)
    monkeypatch.setattr(notification, "send_user_card", failed)
    monkeypatch.setattr(
        "app.modules.hr.service.get_hr_feishu_app_credentials",
        AsyncMock(return_value=("test-app", "test-secret")),
    )
    record = await OffboardingRecordService(db_session).create_record(
        OffboardingRecordCreate(
            employee_id=employee.id,
            offboarding_date=date(2026, 11, 1),
            materials_sent=True,
        )
    )

    assert record.employee_id == employee.id
    assert employee.status == "在职" and not employee.is_deleted
    assert not record.materials_sent
    assert record.materials_sent_at is None
    failed.assert_not_awaited()
    assert record.materials_delivery_pending


@pytest.mark.asyncio
@pytest.mark.parametrize("next_attempt", ["receipt", "expired", "recipient", "app"])
async def test_offboarding_materials_resolve_only_with_a_valid_receipt(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    next_attempt: str,
) -> None:
    from datetime import timedelta

    from app.modules.hr import offboarding_delivery as delivery
    from app.modules.hr.models import Employee
    from app.modules.hr.schemas import OffboardingRecordCreate

    async with AsyncSession(
        bind=await db_session.connection(),
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    ) as db:
        employee = Employee(
            employee_number="801031",
            name="材料补偿",
            department="生产部",
            position="操作员",
            hire_date=date(2020, 1, 1),
            feishu_open_id="ou_notice_origin",
        )
        db.add(employee)
        await db.flush()
        record = await OffboardingRecordService(db).create_record(
            OffboardingRecordCreate(
                employee_id=employee.id, offboarding_date=date(2026, 11, 1)
            )
        )
        await db.commit()

        credentials = AsyncMock(return_value=("test-app", "test-secret"))
        recipient = AsyncMock(return_value=("test-recipient", "user_id"))
        send = AsyncMock(side_effect=["unconfirmed", "om_materials_confirmed"])
        monkeypatch.setattr(delivery, "get_hr_feishu_app_credentials", credentials)
        monkeypatch.setattr(
            delivery, "resolve_feishu_notification_recipient", recipient
        )
        monkeypatch.setattr(
            delivery.notification, "send_user_card_with_message_id", send
        )

        await delivery.deliver_pending_offboarding_materials(db)
        assert record.materials_delivery_pending
        assert record.materials_delivery_attempted_at is not None
        assert not record.materials_sent and record.materials_message_id is None
        assert send.await_args.args[0] == "test-recipient"
        assert send.await_args.kwargs["receive_id_type"] == "user_id"

        if next_attempt == "expired":
            record.materials_delivery_attempted_at -= timedelta(hours=1)
        elif next_attempt == "recipient":
            employee.feishu_open_id = "ou_notice_replaced"
        elif next_attempt == "app":
            credentials.return_value = ("new-test-app", "test-secret")
        await db.commit()
        await delivery.deliver_pending_offboarding_materials(db)
        await db.refresh(record)

        assert not record.materials_delivery_pending
        if next_attempt == "receipt":
            assert record.materials_sent and record.materials_sent_at is not None
            assert record.materials_message_id == "om_materials_confirmed"
            first, second = send.await_args_list
            assert first.kwargs["request_uuid"] == second.kwargs["request_uuid"]
        else:
            assert not record.materials_sent and record.materials_message_id is None
            send.assert_awaited_once()

        await delivery.deliver_pending_offboarding_materials(db)
        assert send.await_count == (2 if next_attempt == "receipt" else 1)


@pytest.mark.asyncio
async def test_materials_are_visible_after_commit_and_sent_by_one_worker(
    mirror_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    from uuid import uuid4

    from sqlalchemy import delete, text

    from app.modules.hr import offboarding_delivery as delivery
    from app.modules.hr.models import Employee
    from app.modules.hr.schemas import OffboardingRecordCreate

    employee_id = uuid4()
    number = f"T-{employee_id.hex[:12]}"
    started = asyncio.Event()
    release = asyncio.Event()

    async def send_once(*args, **kwargs):
        started.set()
        await release.wait()
        return "om_materials_once"

    send = AsyncMock(side_effect=send_once)
    monkeypatch.setattr(delivery.notification, "send_user_card_with_message_id", send)
    monkeypatch.setattr(
        delivery,
        "get_hr_feishu_app_credentials",
        AsyncMock(return_value=("test-app", "test-secret")),
    )
    monkeypatch.setattr(
        delivery,
        "resolve_feishu_notification_recipient",
        AsyncMock(return_value=("test-recipient", "user_id")),
    )
    try:
        async with (
            mirror_session_factory() as writer,
            mirror_session_factory() as first,
            mirror_session_factory() as second,
            mirror_session_factory() as observer,
        ):
            writer.add(
                Employee(
                    id=employee_id,
                    employee_number=number,
                    name="材料测试员工",
                    department="生产部",
                    position="操作员",
                    hire_date=date(2020, 1, 1),
                    feishu_open_id="ou_notice_committed",
                )
            )
            await writer.flush()
            record = await OffboardingRecordService(writer).create_record(
                OffboardingRecordCreate(
                    employee_id=employee_id, offboarding_date=date(2026, 11, 1)
                )
            )
            record_id = record.id
            await delivery.deliver_pending_offboarding_materials(first)
            send.assert_not_awaited()
            await writer.commit()

            one = asyncio.create_task(
                delivery.deliver_pending_offboarding_materials(first)
            )
            two = None
            try:
                await asyncio.wait_for(started.wait(), timeout=5)
                pid = await second.scalar(text("SELECT pg_backend_pid()"))
                two = asyncio.create_task(
                    delivery.deliver_pending_offboarding_materials(second)
                )
                async with asyncio.timeout(5):
                    while not await observer.scalar(
                        text("SELECT cardinality(pg_blocking_pids(:pid))"), {"pid": pid}
                    ):
                        assert not two.done()
                        await asyncio.sleep(0.01)
                release.set()
                await asyncio.wait_for(asyncio.gather(one, two), timeout=5)
                send.assert_awaited_once()
                saved = await observer.get(OffboardingRecord, record_id)
                assert saved is not None and saved.materials_sent
                assert saved.materials_message_id == "om_materials_once"
            finally:
                pending = [task for task in (one, two) if task and not task.done()]
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
    finally:
        async with mirror_session_factory() as cleanup:
            await cleanup.execute(
                delete(OffboardingRecord).where(
                    OffboardingRecord.employee_id == employee_id
                )
            )
            await cleanup.execute(delete(Employee).where(Employee.id == employee_id))
            await cleanup.commit()


@pytest.mark.asyncio
async def test_offboarding_creation_leaves_bitable_pending_until_local_commit(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from uuid import UUID

    from app.main import app
    from app.modules.hr.api import get_offboarding_service
    from app.modules.hr.models import Employee

    employee = Employee(
        employee_number="801027",
        name="本地离职记录",
        department="生产部",
        position="操作员",
        hire_date=date(2020, 1, 1),
        feishu_open_id="ou_notice_route",
    )
    db_session.add(employee)
    await db_session.flush()
    remote = AsyncMock()
    remote.create_record.return_value = {"record_id": "rec-before-commit"}
    monkeypatch.setattr(
        OffboardingRecordService,
        "_get_offboarding_bitable",
        AsyncMock(return_value=(remote, "test-offboarding")),
    )

    monkeypatch.setitem(
        app.dependency_overrides,
        get_offboarding_service,
        lambda: OffboardingRecordService(db_session),
    )
    response = await client.post(
        "/api/v1/hr/offboarding-records",
        json={
            "employee_id": str(employee.id),
            "offboarding_date": "2026-11-01",
            "record_origin": "contact_event",
            "feishu_created_by_dazah": True,
            "feishu_update_fields": {"备注": "伪造"},
        },
    )
    assert response.status_code == 201, response.text
    record = await db_session.get(
        OffboardingRecord, UUID(response.json()["data"]["id"])
    )

    remote.create_record.assert_not_awaited()
    assert record is not None
    assert record.record_origin == OffboardingOrigin.LOCAL
    assert not record.feishu_created_by_dazah
    assert record.feishu_record_id is None
    assert record.feishu_write_pending is True
    assert record.materials_delivery_pending is True
    assert record.feishu_update_fields is None

    updated = await client.put(
        f"/api/v1/hr/offboarding-records/{record.id}",
        json={
            "notes": "台账备注",
            "materials_sent": True,
            "materials_message_id": "om_forged",
            "materials_delivery_pending": False,
            "feishu_record_id": "rec_forged",
            "record_origin": "contact_event",
            "feishu_created_by_dazah": True,
            "feishu_update_fields": {"备注": "伪造"},
        },
    )
    assert updated.status_code == 200, updated.text
    await db_session.refresh(record)
    assert record.notes == "台账备注"
    assert not record.materials_sent and record.materials_message_id is None
    assert record.materials_delivery_pending
    assert record.feishu_record_id is None
    assert record.feishu_update_fields is None
    assert record.record_origin == OffboardingOrigin.LOCAL
    assert not record.feishu_created_by_dazah


@pytest.mark.asyncio
@pytest.mark.parametrize("edit_existing", [False, True])
async def test_offboarding_routes_archive_locally_and_queue_employee_cleanup(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    edit_existing: bool,
) -> None:
    from app.main import app
    from app.modules.hr.api import get_offboarding_service
    from app.modules.hr.feishu.bitable import feishu_table_key
    from app.modules.hr.feishu.client import FeishuClient
    from app.modules.hr.models import Employee

    employee = Employee(
        employee_number="801032", name="离职清理测试", department="生产部",
        position="操作员", hire_date=date(2020, 1, 1), status="在职",
        feishu_record_id="rec-roster",
        feishu_source_key=feishu_table_key("test-app", "test-roster"),
    )
    db_session.add(employee)
    await db_session.flush()
    request = AsyncMock()
    monkeypatch.setattr(FeishuClient, "request", request)
    monkeypatch.setitem(
        app.dependency_overrides, get_offboarding_service,
        lambda: OffboardingRecordService(db_session),
    )
    base = "/api/v1/hr/offboarding-records"
    if edit_existing:
        record = OffboardingRecord(
            employee_id=employee.id, employee_number=employee.employee_number,
            name=employee.name, offboarding_date=date(2026, 11, 1), status="在职",
        )
        db_session.add(record)
        await db_session.flush()
        response = await client.put(f"{base}/{record.id}", json={"status": "离职"})
    else:
        response = await client.post(base, json={
            "employee_id": str(employee.id), "offboarding_date": "2026-11-01",
            "status": "离职",
        })
    assert response.status_code == (200 if edit_existing else 201), response.text
    await db_session.refresh(employee)
    assert employee.status == "离职"
    assert employee.is_deleted and employee.feishu_retirement_pending
    assert employee.feishu_retired_record_key
    request.assert_not_awaited()


async def _seed_entity_setting(session: AsyncSession) -> None:
    from sqlalchemy import select

    row = (
        await session.execute(
            select(HrFeishuEntitySetting).where(
                HrFeishuEntitySetting.entity_code == "offboarding_record"
            )
        )
    ).scalar_one_or_none()
    if row is None:
        session.add(
            HrFeishuEntitySetting(
                entity_code="offboarding_record",
                entity_name="离职管理",
                entity_group="人事台账",
                app_token="test_app_token",
                base_table_id="tbl_off",
                is_enabled=True,
                enable_push_to_feishu=True,
                enable_pull_from_feishu=True,
            )
        )
    else:
        row.app_token = "test_app_token"
        row.base_table_id = "tbl_off"
        row.is_enabled = True
        row.enable_push_to_feishu = True
        row.enable_pull_from_feishu = True
    await session.flush()


@pytest.mark.asyncio
@pytest.mark.parametrize("binding", ["scoped", "unknown_intent", "unscoped"])
async def test_bitable_bound_edit_retries_only_approved_fields(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, binding: str,
) -> None:
    from app.modules.hr.offboarding_bitable import deliver_pending_offboarding_bitable
    from app.modules.hr.schemas import OffboardingRecordUpdate

    async with AsyncSession(
        bind=await db_session.connection(),
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    ) as db:
        await _seed_entity_setting(db)
        record = OffboardingRecord(
            name="编辑回归",
            employee_number="801035",
            status="离职",
            offboarding_date=date(2023, 11, 15),
            reason="旧离职原因",
            notes="旧备注",
            phone="13000000000",
            feishu_record_id="rec_bound",
            feishu_write_source_key=(
                OFFBOARDING_SOURCE if binding != "unscoped" else None
            ),
            feishu_write_pending=binding != "scoped",
        )
        db.add(record)
        await db.commit()
        record_id = record.id
        remote = {
            "离职原因": "飞书已更正原因", "联系电话": 13000000000, "备注": "旧备注",
        }

        async def update(_table, _record_id, fields):
            remote.update(fields)
            return {"record_id": _record_id, "fields": fields}

        write = AsyncMock(return_value={"record_id": "rec_wrong"})
        monkeypatch.setattr(BitableClient, "update_record", write)
        rows = [_feishu_row("rec_bound", "编辑回归", "801035", "飞书已更正原因")]
        rows[0]["fields"].update(remote)

        async def read_bound(_table, _record_id):
            return {**rows[0], "fields": {**rows[0]["fields"], **remote}}

        monkeypatch.setattr(
            BitableClient, "search_records", AsyncMock(return_value=rows)
        )
        monkeypatch.setattr(
            BitableClient, "get_record", AsyncMock(side_effect=read_bound)
        )
        monkeypatch.setattr(
            "app.modules.hr.service.get_hr_feishu_app_credentials",
            AsyncMock(return_value=("app_id", "app_secret")),
        )
        await deliver_pending_offboarding_bitable(db)
        write.assert_not_awaited()

        service = OffboardingRecordService(db)
        await service.update_record(
            record_id, OffboardingRecordUpdate(reason="旧离职原因", notes="新备注")
        )
        await db.commit()
        await deliver_pending_offboarding_bitable(db)
        if binding == "unscoped":
            write.assert_not_awaited()
            await db.refresh(record)
            assert record.feishu_write_source_key == OFFBOARDING_SOURCE
            assert record.feishu_update_fields == {"备注": "新备注"}
            await deliver_pending_offboarding_bitable(db)
        write.assert_awaited_once_with("tbl_off", "rec_bound", {"备注": "新备注"})
        await db.refresh(record)
        assert record.feishu_write_pending

        await service.update_record(record_id, OffboardingRecordUpdate(phone=None))
        await db.commit()
        write.side_effect = update
        await deliver_pending_offboarding_bitable(db)
        write.assert_awaited_with(
            "tbl_off", "rec_bound", {"备注": "新备注", "联系电话": None}
        )
        assert remote == {
            "离职原因": "飞书已更正原因", "备注": "新备注", "联系电话": None,
        }
        await db.refresh(record)
        assert not record.feishu_write_pending
        assert record.feishu_update_fields is None

        await service.update_record(
            record_id, OffboardingRecordUpdate(phone="13200000000")
        )
        await service.update_record(
            record_id, OffboardingRecordUpdate(phone="+86 13200000000")
        )
        await db.commit()
        write.reset_mock()
        await deliver_pending_offboarding_bitable(db)
        write.assert_not_awaited()
        assert record.phone == "+86 13200000000"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "outcome",
    ["concurrent_edit", "already_applied", "lost_receipt", "missing_baseline",
     "wrong_values", "missing_target", "partial_match"],
)
async def test_bitable_update_checks_original_value_before_writing(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, outcome: str,
) -> None:
    from app.modules.hr.offboarding_bitable import deliver_pending_offboarding_bitable
    from app.modules.hr.schemas import OffboardingRecordUpdate

    async with AsyncSession(
        bind=await db_session.connection(),
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    ) as db:
        await _seed_entity_setting(db)
        record = OffboardingRecord(
            name="测试员工",
            offboarding_date=date(2023, 11, 15),
            notes="旧备注",
            feishu_record_id="rec_conflict",
            feishu_write_source_key=OFFBOARDING_SOURCE,
        )
        db.add(record)
        await db.commit()
        record_id = record.id
        if outcome == "missing_baseline":
            record.notes = "本地新备注"
            record.feishu_write_pending = True
            record.feishu_update_fields = {"备注": "本地新备注"}
        else:
            service = OffboardingRecordService(db)
            await service.update_record(
                record_id, OffboardingRecordUpdate(notes="本地暂存")
            )
            await service.update_record(
                record_id, OffboardingRecordUpdate(notes="本地新备注")
            )
        await db.commit()

        remote = {"备注": [{"text": "旧备注", "type": "text"}]}
        if outcome == "concurrent_edit":
            remote["备注"].append({"text": "飞书追加", "type": "text"})
        if outcome == "already_applied":
            remote["备注"] = [{"text": "本地新备注", "type": "text"}]
        if outcome == "partial_match":
            remote["备注"] = [{"text": "本地新备注", "type": "text"}]
            await OffboardingRecordService(db).update_record(
                record_id, OffboardingRecordUpdate(reason="新增原因")
            )
            await db.commit()

        async def read(_table, _record_id):
            if outcome == "missing_target":
                return None
            return {"record_id": _record_id, "fields": remote.copy()}

        async def write(_table, _record_id, fields):
            if outcome == "wrong_values":
                return {"record_id": _record_id, "fields": remote.copy()}
            remote.update(fields)
            if outcome == "partial_match":
                return {"record_id": _record_id, "fields": fields}
            raise TimeoutError("synthetic lost update receipt")

        update = AsyncMock(side_effect=write)
        monkeypatch.setattr(BitableClient, "get_record", AsyncMock(side_effect=read))
        monkeypatch.setattr(BitableClient, "update_record", update)
        monkeypatch.setattr(
            "app.modules.hr.service.get_hr_feishu_app_credentials",
            AsyncMock(return_value=("app_id", "app_secret")),
        )

        await deliver_pending_offboarding_bitable(db)
        await db.refresh(record)
        if outcome == "lost_receipt":
            assert record.feishu_write_pending
            await deliver_pending_offboarding_bitable(db)
            update.assert_awaited_once()
        elif outcome == "wrong_values":
            update.assert_awaited_once()
        elif outcome == "partial_match":
            update.assert_awaited_once_with(
                "tbl_off", "rec_conflict", {"离职原因": "新增原因"}
            )
        else:
            update.assert_not_awaited()
        await db.refresh(record)
        assert record.notes == "本地新备注"
        settled = outcome in {"already_applied", "lost_receipt", "partial_match"}
        assert record.feishu_write_pending is not settled
        assert record.feishu_write_issue == {
            "concurrent_edit": "field_changed",
            "missing_baseline": "missing_baseline",
            "missing_target": "target_missing",
        }.get(outcome)
        if outcome == "concurrent_edit":
            assert remote["备注"][-1]["text"] == "飞书追加"
            remote["备注"] = "本地新备注"
            await deliver_pending_offboarding_bitable(db)
            await db.refresh(record)
            assert record.feishu_write_issue is None and not record.feishu_write_pending
            update.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "after_timeout", ["read_back", "source_switch", "late_read", "changed_payload"]
)
async def test_bitable_write_recovers_a_lost_receipt_without_creating_twice(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, after_timeout: str
) -> None:
    from uuid import UUID

    from httpx import ReadTimeout
    from sqlalchemy import select

    from app.modules.hr.feishu.client import FeishuClient
    from app.modules.hr.offboarding_bitable import deliver_pending_offboarding_bitable
    from app.modules.hr.schemas import OffboardingRecordUpdate
    from app.platform.integrations.feishu.client import FeishuApiError

    async with AsyncSession(
        bind=await db_session.connection(),
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    ) as db:
        await _seed_entity_setting(db)
        record = OffboardingRecord(
            name="测试离职",
            employee_number="801028",
            status="离职",
            offboarding_date=date(2026, 11, 1),
            feishu_write_pending=True,
        )
        db.add(record)
        await db.commit()
        record_id = record.id
        monkeypatch.setattr(
            "app.modules.hr.service.get_hr_feishu_app_credentials",
            AsyncMock(return_value=("test-app", "test-secret")),
        )
        stored = []
        tokens = []
        updates = []
        calls = []
        hide_record = False
        correct_update = True

        async def request(self, method, path, **kwargs):
            calls.append(path)
            if method == "GET" and path.endswith("/records/rec-confirmed"):
                return {"record": stored[0]}
            if method == "GET" or path.endswith("/search"):
                items = [] if hide_record else stored.copy()
                return {"items": items, "total": len(items), "has_more": False}
            if method == "POST":
                tokens.append(kwargs["params"]["client_token"])
                if len(tokens) > 1:
                    raise FeishuApiError(1255006, "synthetic idempotency conflict")
                stored.append(
                    {"record_id": "rec-confirmed", "fields": kwargs["json"]["fields"]}
                )
                raise ReadTimeout("synthetic lost receipt")
            updates.append(path)
            if correct_update:
                stored[0]["fields"].update(kwargs["json"]["fields"])
            return {
                "record": {
                    "record_id": "rec-confirmed" if correct_update else "rec-wrong"
                }
            }

        monkeypatch.setattr(FeishuClient, "request", request)
        await deliver_pending_offboarding_bitable(db)
        record = await db.get(OffboardingRecord, record_id)
        assert record is not None and record.feishu_write_pending
        assert record.feishu_create_attempt is not None
        assert record.feishu_record_id is None
        assert [UUID(token, version=4) for token in tokens] == [record_id]

        if after_timeout == "source_switch":
            setting = await db.scalar(
                select(HrFeishuEntitySetting).where(
                    HrFeishuEntitySetting.entity_code == "offboarding_record"
                )
            )
            assert setting is not None
            setting.base_table_id = "test-new-offboarding"
            await db.commit()
            previous_calls = len(calls)
            await deliver_pending_offboarding_bitable(db)
            assert len(calls) == previous_calls
            await db.refresh(setting)
            setting.base_table_id = "tbl_off"
            await db.commit()
        elif after_timeout == "late_read":
            hide_record = True
            await deliver_pending_offboarding_bitable(db)
            assert tokens == [str(record_id), str(record_id)]
            hide_record = False

        pull = await OffboardingRecordService(db).sync_from_feishu()
        assert pull["created"] == 0
        rows = (
            await db.scalars(
                select(OffboardingRecord.id).where(
                    OffboardingRecord.employee_number == "801028"
                )
            )
        ).all()
        assert rows == [record_id]

        stored[0]["fields"]["备注"] = "飞书人工更正"
        if after_timeout == "changed_payload":
            record = await db.get(OffboardingRecord, record_id)
            assert record is not None
            record.notes = "本地确认前修改"
            await db.commit()

        await deliver_pending_offboarding_bitable(db)
        await db.refresh(record)
        assert len(stored) == 1 and not updates
        assert stored[0]["fields"]["备注"] == "飞书人工更正"
        if after_timeout == "changed_payload":
            assert record.feishu_record_id is None and record.feishu_write_pending
            assert record.notes == "本地确认前修改"
            return
        assert record.feishu_record_id == "rec-confirmed"
        assert not record.feishu_write_pending
        assert len(tokens) == (2 if after_timeout == "late_read" else 1)

        await OffboardingRecordService(db).sync_from_feishu()
        await OffboardingRecordService(db).update_record(
            record_id, OffboardingRecordUpdate(notes="关联已确认后的业务修改")
        )
        await db.commit()
        correct_update = False
        await deliver_pending_offboarding_bitable(db)
        await db.refresh(record)
        assert record.feishu_write_pending
        assert record.feishu_record_id == "rec-confirmed"
        correct_update = True
        await deliver_pending_offboarding_bitable(db)
        await db.refresh(record)
        assert not record.feishu_write_pending
        assert len(updates) == 2 and all(
            path.endswith("/records/rec-confirmed") for path in updates
        )


@pytest.fixture
def mock_feishu(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_search_records(self, table_id: str, **kwargs):
        return RAW_RECORDS

    monkeypatch.setattr(BitableClient, "search_records", fake_search_records)
    monkeypatch.setattr(
        "app.modules.hr.service.get_hr_feishu_app_credentials",
        AsyncMock(return_value=("app_id", "app_secret")),
    )



@pytest.fixture(autouse=True)
def _safe_commit(db_session, monkeypatch):
    """同步类 service 内部会 session.commit()；测试内降级为 flush 保持隔离。"""
    monkeypatch.setattr(db_session, "commit", db_session.flush, raising=False)

@pytest.mark.asyncio
async def test_sync_creates_record_with_correct_fields(
    db_session: AsyncSession, mock_feishu,
) -> None:
    """新记录：域账户/职位/岗位按正确字段名解析；在职=离职 → 本地在职状态=离职。"""
    await _seed_entity_setting(db_session)
    svc = OffboardingRecordService(db_session)
    stats = await svc.sync_from_feishu()
    assert stats["created"] == 2
    rec = await svc.repo.get_by_feishu_record_id(
        "rec_departed", source_key=OFFBOARDING_SOURCE
    )
    assert rec is not None
    assert rec.domain_account == "zhangsan"   # 来自「域账户」字段
    assert rec.position == "工程师"           # 来自「职位/岗位」字段
    assert rec.level == "P3"
    assert rec.status == "离职"


@pytest.mark.asyncio
async def test_sync_empty_does_not_overwrite_local(
    db_session: AsyncSession, mock_feishu,
) -> None:
    """在职状态为空的飞书记录：不覆盖本地已有的在职/域账号/职务。"""
    await _seed_entity_setting(db_session)
    local = OffboardingRecord(
        feishu_record_id="rec_empty",
        name="李四",
        employee_number="1002",
        domain_account="lisi_old",
        position="QA",
        status="离职",
        offboarding_date=date(2023, 1, 1),
    )
    db_session.add(local)
    await db_session.flush()

    svc = OffboardingRecordService(db_session)
    stats = await svc.sync_from_feishu()
    assert stats["created"] == 1  # rec_departed 新建
    assert stats["updated"] == 1  # rec_empty 更新
    rec = await svc.repo.get_by_feishu_record_id(
        "rec_empty", source_key=OFFBOARDING_SOURCE
    )
    assert rec is not None
    # 空值不覆盖本地已有值
    assert rec.status == "离职"
    assert rec.domain_account == "lisi_old"
    assert rec.position == "QA"


@pytest.mark.asyncio
@pytest.mark.parametrize("linked", [False, True])
async def test_update_status_departed_snapshots_employee(
    db_session: AsyncSession, linked: bool,
) -> None:
    """在职状态→离职时，把员工档案对应信息整体转抄进离职台账（含软删员工）。"""
    from app.modules.hr.models import Employee
    from app.modules.hr.schemas import OffboardingRecordUpdate

    emp = Employee(
        name="转抄甲",
        employee_number="ZS001",
        domain_account="zhuanchaojia",
        department="质量部",
        sub_department="QA",
        position="质量监督员",
        level="P3",
        gender="男",
        ethnic_group="汉族",
        id_card="110101199001011234",
        education="本科",
        school="测试大学",
        phone="13800000000",
        email="a@test.com",
        hire_date=date(2019, 3, 1),
        work_years=5,
        # Employee 为 Date、OffboardingRecord 为 String 的合同字段（验证类型转换）
        contract_end_2=date(2024, 1, 1),
        contract_start_3=date(2024, 2, 1),
        status="在职",
    )
    db_session.add(emp)
    await db_session.flush()
    rec = OffboardingRecord(
        name="转抄甲",
        employee_number="ZS001",
        employee_id=emp.id,
        status="在职",
        offboarding_date=date(2023, 1, 1),
        feishu_record_id="rec_snapshot" if linked else None,
        feishu_write_source_key=OFFBOARDING_SOURCE if linked else None,
    )
    db_session.add(rec)
    await db_session.flush()
    # 模拟自动转离职后的软删员工
    emp.is_deleted = True
    await db_session.flush()

    svc = OffboardingRecordService(db_session)
    updated = await svc.update_record(
        rec.id, OffboardingRecordUpdate(status="离职")
    )
    assert updated.status == "离职"
    assert updated.feishu_update_fields == ({"在职状态": "离职"} if linked else None)
    # 员工档案字段被转抄进离职台账
    assert updated.domain_account == "zhuanchaojia"
    assert updated.position == "质量监督员"
    assert updated.level == "P3"
    assert updated.gender == "男"
    assert updated.ethnic_group == "汉族"
    assert updated.id_card == "110101199001011234"
    assert updated.education == "本科"
    assert updated.school == "测试大学"
    assert updated.phone == "13800000000"
    assert updated.email == "a@test.com"
    assert updated.sub_department == "QA"
    # work_years 类型：Employee Integer → OffboardingRecord String
    assert updated.work_years == "5"
    # 合同日期字段：Employee Date → OffboardingRecord String，转成 YYYY-MM-DD
    assert updated.contract_end_2 == "2024-01-01"
    assert updated.contract_start_3 == "2024-02-01"


@pytest.mark.asyncio
async def test_create_record_snapshots_employee(
    db_session: AsyncSession,
) -> None:
    """创建离职台账时，自动把员工档案对应信息转抄进来。"""
    from app.modules.hr.models import Employee
    from app.modules.hr.schemas import OffboardingRecordCreate

    emp = Employee(
        name="转抄乙",
        employee_number="ZS002",
        domain_account="zhuanchao_yi",
        department="生产部",
        position="班长",
        id_card="110101199202022345",
        education="大专",
        hire_date=date(2020, 1, 1),
        status="在职",
    )
    db_session.add(emp)
    await db_session.flush()

    svc = OffboardingRecordService(db_session)
    created = await svc.create_record(
        OffboardingRecordCreate(
            employee_id=emp.id,
            employee_number="ZS002",
            name="转抄乙",
            offboarding_type="辞职",
            offboarding_date=date(2023, 1, 1),
            status="离职",
        )
    )
    assert created.employee_id == emp.id
    assert created.status == "离职"
    # 已离职创建：员工档案字段被转抄
    assert created.domain_account == "zhuanchao_yi"
    assert created.position == "班长"
    assert created.department == "生产部"
    assert created.id_card == "110101199202022345"
    assert created.education == "大专"
    # 员工在职状态同步为离职 + 员工档案被软删（已离职创建联动）
    refreshed = await db_session.get(Employee, emp.id)
    assert refreshed.status == "离职"
    assert refreshed.is_deleted is True


@pytest.mark.asyncio
async def test_upsert_by_employee_number_skips_departed(
    db_session: AsyncSession,
) -> None:
    """飞书同步 upsert：已离职/已软删的员工跳过不复活，保持离职状态。"""
    from app.modules.hr.models import Employee
    from app.modules.hr.repository import EmployeeRepository

    emp = Employee(
        employee_number="RS001",
        name="离职甲",
        department="生产部",
        position="班长",
        hire_date=date(2020, 1, 1),
        status="离职",
        is_deleted=True,
    )
    db_session.add(emp)
    await db_session.flush()

    repo = EmployeeRepository(db_session)
    data = {
        "employee_number": "RS001",
        "name": "离职甲",
        "department": "生产部",
        "position": "副班长",
        "status": "在职",
        "hire_date": date(2020, 1, 1),
    }
    result = await repo.upsert_by_employee_number(data)
    assert result == "skipped"
    refreshed = await db_session.get(Employee, emp.id)
    assert refreshed.is_deleted is True  # 保持软删
    assert refreshed.status == "离职"  # 保持离职
    assert refreshed.position == "班长"  # 未被飞书数据覆盖


@pytest.mark.asyncio
async def test_update_feishu_failure_does_not_block_local_update(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """飞书同步失败时，本地更新不被打断、不因飞书异常回滚（与创建时行为一致）。

    回归场景：云端离职管理把在职状态改为「离职」时报
    「An error occurred in the Server Components render」——
    update_record 里 _sync_to_feishu 裸调用，飞书多维表格异常直接 500。
    """
    from unittest.mock import AsyncMock

    from app.modules.hr.models import Employee
    from app.modules.hr.schemas import OffboardingRecordUpdate

    emp = Employee(
        name="飞书失败甲",
        employee_number="FS001",
        department="QA",
        position="QA",
        hire_date=date(2020, 1, 1),
        status="在职",
    )
    db_session.add(emp)
    await db_session.flush()
    rec = OffboardingRecord(
        name="飞书失败甲",
        employee_id=emp.id,
        status="在职",
        offboarding_date=date(2023, 1, 1),
    )
    db_session.add(rec)
    await db_session.flush()

    async def fake_pair(self):
        client = AsyncMock()
        client.update_record = AsyncMock(side_effect=RuntimeError("飞书表字段不匹配"))
        client.create_record = AsyncMock(side_effect=RuntimeError("飞书表字段不匹配"))
        return client, "tbl_off"

    monkeypatch.setattr(
        OffboardingRecordService, "_get_offboarding_bitable", fake_pair
    )

    svc = OffboardingRecordService(db_session)
    updated = await svc.update_record(
        rec.id, OffboardingRecordUpdate(status="离职")
    )
    assert updated.status == "离职"
    refreshed = await db_session.get(Employee, emp.id)
    assert refreshed.status == "离职"  # 员工档案联动仍提交


@pytest.mark.asyncio
async def test_sync_to_feishu_text_fields_coerced_to_str(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """年龄等数值列写给飞书 Text 字段时必须转字符串。

    回归：离职台账 age 为 Integer，原 `_s(v)=v if v else ""` 会把 int 原样传给
    飞书「年龄」文本字段，触发 TextFieldConvFail（code=1254060），
    导致云端离职管理「在职→离职」时飞书同步异常。
    """

    from app.modules.hr.models import OffboardingRecord

    rec = OffboardingRecord(
        name="年龄甲",
        employee_number="AGE001",
        age=51,
        status="离职",
        offboarding_date=date(2023, 1, 1),
    )
    db_session.add(rec)
    await db_session.flush()

    created_fields = OffboardingRecordService.offboarding_feishu_fields(rec)
    assert isinstance(created_fields["年龄"], str)
    assert created_fields["年龄"] == "51"
    assert isinstance(created_fields["姓名"], str)
    assert created_fields["姓名"] == "年龄甲"
    assert isinstance(created_fields["在职状态"], str)


@pytest.mark.asyncio
async def test_sync_from_feishu_fills_birth_age_from_employee(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """飞书拉取时，离职表未维护出生年月/年龄，回退到员工档案补全。

    回归：云端离职管理的出生年月/年龄本地有值、飞书多维表格却为空——
    同步方向错误/缺失导致字段丢失，需从员工档案（权威来源）回退。
    """
    from app.modules.hr.models import Employee

    emp = Employee(
        name="回退甲",
        employee_number="HB001",
        department="QA",
        position="QA",
        hire_date=date(2020, 1, 1),
        birth_year=1980,
        birth_month=4,
        birth_day=23,
        age=46,
        status="在职",
    )
    db_session.add(emp)
    await db_session.flush()

    async def fake_search_records(self, table_id: str, **kwargs):
        return [
            {
                "record_id": "rec_birth_fallback",
                "fields": {
                    "姓名": "回退甲",
                    "工号": "HB001",
                    "在职状态": "离职",
                    "最后工作日": 1700000000000,
                    # 出生年月/年龄 缺失（飞书离职表未维护）
                },
            }
        ]

    monkeypatch.setattr(BitableClient, "search_records", fake_search_records)
    monkeypatch.setattr(
        "app.modules.hr.service.get_hr_feishu_app_credentials",
        AsyncMock(return_value=("app_id", "app_secret")),
    )
    await _seed_entity_setting(db_session)

    svc = OffboardingRecordService(db_session)
    stats = await svc.sync_from_feishu()
    assert stats["created"] == 1
    rec = await svc.repo.get_by_feishu_record_id(
        "rec_birth_fallback", source_key=OFFBOARDING_SOURCE
    )
    assert rec is not None
    assert rec.birth_year == 1980
    assert rec.birth_month == 4
    assert rec.birth_day == 23
    assert rec.age == 46


# ─── 同工号同名去重（自动转离职 vs HR 手动录入）───


def _feishu_row(record_id: str, name: str, emp_no: str, reason: str) -> dict:
    return {
        "record_id": record_id,
        "fields": {
            "姓名": name,
            "工号": emp_no,
            "在职状态": "离职",
            "最后工作日": "2023-11-15",
            "离职原因": reason,
            "离职类型": "正常离职",
        },
    }


def _mock_dedup_target_reads(monkeypatch: pytest.MonkeyPatch, rows: list[dict]) -> None:
    async def get_record(_client, _table: str, record_id: str):
        return next((row for row in rows if row["record_id"] == record_id), None)

    monkeypatch.setattr(BitableClient, "get_record", get_record)


def _verified_auto_record(**data) -> OffboardingRecord:
    linked = bool(data.get("feishu_record_id"))
    return OffboardingRecord(
        **data,
        record_origin=OffboardingOrigin.CONTACT_EVENT,
        feishu_created_by_dazah=linked,
        feishu_write_source_key=OFFBOARDING_SOURCE if linked else None,
    )


@pytest.mark.asyncio
async def test_offboarding_sync_does_not_infer_auto_origin_from_editable_reason(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _seed_entity_setting(db_session)
    rows = [
        _feishu_row("human-note", "人工台账", "HUMAN-1", "人工补录：未自动转离职"),
        _feishu_row("human-keeper", "人工台账", "HUMAN-1", "合同到期"),
    ]
    rows[0]["fields"]["record_origin"] = "contact_event"
    rows[0]["fields"]["feishu_created_by_dazah"] = True
    _mock_dedup_target_reads(monkeypatch, rows)
    monkeypatch.setattr(BitableClient, "search_records", AsyncMock(return_value=rows))
    delete = AsyncMock(
        return_value={"record_id": "human-note", "deleted": True},
    )
    monkeypatch.setattr(BitableClient, "delete_record", delete)
    monkeypatch.setattr(
        "app.modules.hr.service.get_hr_feishu_app_credentials",
        AsyncMock(return_value=("app_id", "app_secret")),
    )
    svc = OffboardingRecordService(db_session)
    stats = await svc.sync_from_feishu()
    assert stats["dedup_deleted"] == 0
    delete.assert_not_awaited()
    saved = await svc.repo.get_by_feishu_record_id(
        "human-note", source_key=OFFBOARDING_SOURCE,
    )
    assert saved is not None and saved.record_origin == OffboardingOrigin.FEISHU
    assert not saved.feishu_created_by_dazah


@pytest.mark.asyncio
@pytest.mark.parametrize("snapshot", ["complete", "empty", "partial", "protected"])
async def test_offboarding_pull_reconciles_only_confirmed_current_source(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, snapshot: str,
) -> None:
    source = OFFBOARDING_SOURCE
    previous = OffboardingRecord(
        name="旧表记录",
        offboarding_date=date(2023, 11, 15),
        feishu_record_id="same_id",
        feishu_write_source_key=feishu_table_key("test_app_token", "old_table"),
    )
    stale = OffboardingRecord(
        name="当前表缺失记录",
        record_origin=OffboardingOrigin.FEISHU,
        offboarding_date=date(2023, 11, 15),
        feishu_record_id="current_missing",
        feishu_write_source_key=source,
    )
    legacy = OffboardingRecord(
        name="旧记录", offboarding_date=date(2023, 11, 15),
        feishu_record_id="legacy_missing",
    )
    scoped_legacy = OffboardingRecord(
        name="已关联旧记录",
        offboarding_date=date(2023, 11, 15),
        feishu_record_id="scoped_legacy_missing",
        feishu_write_source_key=source,
    )
    db_session.add_all([previous, stale, legacy, scoped_legacy])
    await _seed_entity_setting(db_session)
    rows = [_feishu_row("same_id", "新表记录", "SOURCE-1", "合同到期")]
    if snapshot == "empty":
        rows.clear()
    elif snapshot == "partial":
        rows.append({"record_id": "bad_row", "fields": None})
    elif snapshot == "protected":
        pending = OffboardingRecord(
            name="待确认写入", employee_number="8129005",
            offboarding_date=date(2023, 11, 15),
            feishu_record_id="pending_write", feishu_write_source_key=source,
            feishu_write_pending=True,
        )
        db_session.add(pending)
        await db_session.flush()
        rows = [_feishu_row("pending_write", "待确认写入", "8129005", "辞职")]
    monkeypatch.setattr(BitableClient, "search_records", AsyncMock(return_value=rows))
    monkeypatch.setattr(
        "app.modules.hr.service.get_hr_feishu_app_credentials",
        AsyncMock(return_value=("app_id", "app_secret")),
    )
    svc = OffboardingRecordService(db_session)
    stats = await svc.sync_from_feishu()
    assert stats["created"] == (snapshot in {"complete", "partial"})
    assert stats["deleted"] == (snapshot == "complete")
    assert stats["reconciliation"] == {
        "empty": "empty_snapshot", "partial": "invalid_rows", "complete": "applied",
        "protected": "unverified_rows",
    }[snapshot]
    assert stats["row_failed"] == (snapshot == "partial")
    assert stats["skipped"] == (snapshot == "protected")
    assert stats["dedup_pending"] == 0
    assert not previous.is_deleted and previous.name == "旧表记录"
    assert not legacy.is_deleted
    assert not scoped_legacy.is_deleted
    assert stale.is_deleted == (snapshot == "complete")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case", ["different_employment", "disabled", "bad_receipt", "replay"]
)
async def test_offboarding_dedup_requires_same_event_and_verified_delete(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, case: str,
) -> None:
    from sqlalchemy import select

    from app.modules.hr.models import Employee

    await _seed_entity_setting(db_session)
    if case == "disabled":
        setting = await db_session.scalar(
            select(HrFeishuEntitySetting).where(
                HrFeishuEntitySetting.entity_code == "offboarding_record"
            )
        )
        assert setting is not None
        setting.enable_push_to_feishu = False
    employee = Employee(
        name="重复事件",
        employee_number="REHIRE-1",
        department="QA",
        position="QA",
        hire_date=date(2024, 1, 1),
        status="在职",
        birth_year=1980,
    )
    db_session.add(employee)
    await db_session.flush()
    auto = _feishu_row(
        "auto_event", employee.name, employee.employee_number, "自动转离职"
    )
    manual = _feishu_row(
        "manual_event", employee.name, employee.employee_number, "合同到期"
    )
    if case == "different_employment":
        manual["fields"]["最后工作日"] = "2025-02-01"
    rows = [auto, manual]
    db_session.add(_verified_auto_record(
        feishu_record_id="auto_event",
        name=employee.name,
        employee_number=employee.employee_number,
        offboarding_date=date(2023, 11, 15),
        reason="已核对原因",
    ))
    auto["fields"]["离职原因"] = "更新后的离职原因"
    _mock_dedup_target_reads(monkeypatch, rows)
    delete = AsyncMock(return_value={
        "record_id": "unrelated" if case == "bad_receipt" else "auto_event",
        "deleted": True,
    })
    monkeypatch.setattr(BitableClient, "search_records", AsyncMock(return_value=rows))
    monkeypatch.setattr(BitableClient, "delete_record", delete)
    monkeypatch.setattr(
        "app.modules.hr.service.get_hr_feishu_app_credentials",
        AsyncMock(return_value=("app_id", "app_secret")),
    )
    svc = OffboardingRecordService(db_session)
    stats = await svc.sync_from_feishu()
    assert stats["dedup_deleted"] == (case == "replay")
    assert stats["failed"] == (case == "bad_receipt")
    assert delete.await_count == (case in {"bad_receipt", "replay"})
    if case == "different_employment":
        old = await svc.repo.get_by_feishu_record_id(
            "auto_event", source_key=OFFBOARDING_SOURCE
        )
        recent = await svc.repo.get_by_feishu_record_id(
            "manual_event", source_key=OFFBOARDING_SOURCE
        )
        assert old is not None and old.employee_id is None and old.birth_year is None
        assert recent is not None and recent.employee_id == employee.id
        from app.modules.hr.schemas import OffboardingRecordUpdate

        await svc.update_record(old.id, OffboardingRecordUpdate(status="离职"))
        await db_session.refresh(employee)
        assert not employee.is_deleted and employee.status == "在职"
    if case == "replay":
        stats = await svc.sync_from_feishu()
        assert stats["created"] == stats["dedup_deleted"] == 0
        assert delete.await_count == 1


@pytest.mark.asyncio
async def test_offboarding_delete_route_keeps_record_until_source_and_receipt_confirmed(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqlalchemy import select

    from app.main import app
    from app.modules.hr.api import get_offboarding_service
    from app.platform.audit.models import AuditLog
    from app.platform.identity.deps import get_current_user
    from app.platform.identity.models import User
    from app.platform.integrations.feishu.client import FeishuApiError

    await _seed_entity_setting(db_session)
    actor = User(name="离职审计测试管理员", role="admin", auth_source="local")
    record = OffboardingRecord(
        name="待核对", employee_number="DELETE-01",
        offboarding_date=date(2023, 11, 15), feishu_record_id="delete_me",
    )
    db_session.add_all([actor, record])
    await db_session.flush()

    async def authenticated_actor() -> User:
        return actor

    monkeypatch.setitem(app.dependency_overrides, get_current_user, authenticated_actor)
    delete = AsyncMock(side_effect=[
        TimeoutError(),
        FeishuApiError(1254043, "RecordIdNotFound"),
    ])
    monkeypatch.setattr(BitableClient, "delete_record", delete)
    search = AsyncMock(return_value=[
        _feishu_row("delete_me", "待核对", "DELETE-01", "辞职"),
    ])
    monkeypatch.setattr(BitableClient, "search_records", search)
    monkeypatch.setattr(
        "app.modules.hr.service.get_hr_feishu_app_credentials",
        AsyncMock(return_value=("app_id", "app_secret")),
    )
    monkeypatch.setitem(
        app.dependency_overrides, get_offboarding_service,
        lambda: OffboardingRecordService(db_session),
    )
    path = "/api/v1/hr/offboarding-records"
    assert (await client.delete(f"{path}/{record.id}")).status_code == 409
    delete.assert_not_awaited()

    pulled = await client.post(f"{path}/sync-from-feishu")
    assert pulled.status_code == 200, pulled.text
    assert pulled.json()["data"]["updated"] == 1
    assert record.feishu_write_source_key == OFFBOARDING_SOURCE
    accepted = await client.delete(f"{path}/{record.id}")
    assert accepted.status_code == 202
    assert accepted.json()["data"] == {"state": "pending"}
    assert record.feishu_delete_pending and not record.is_deleted
    assert not record.feishu_delete_confirmed
    edit = await client.put(f"{path}/{record.id}", json={"notes": "待删除"})
    assert edit.status_code == 409
    certificate = await client.post(f"{path}/{record.id}/certificate")
    assert certificate.status_code == 409
    setting = await db_session.scalar(
        select(HrFeishuEntitySetting).where(
            HrFeishuEntitySetting.entity_code == "offboarding_record"
        )
    )
    assert setting is not None
    setting.base_table_id = "other-offboarding-table"
    await db_session.flush()
    accepted = await client.delete(f"{path}/{record.id}")
    assert accepted.status_code == 202
    delete.assert_awaited_once()
    await db_session.refresh(setting)
    setting.base_table_id = "tbl_off"
    await db_session.flush()
    completed = await client.delete(f"{path}/{record.id}")
    assert completed.status_code == 200
    assert completed.json()["data"] == {"state": "deleted"}
    assert record.is_deleted and record.feishu_delete_confirmed
    assert not record.feishu_delete_pending
    delete_audits = (await db_session.scalars(
        select(AuditLog).where(
            AuditLog.resource_id == record.id, AuditLog.action == "登记离职台账删除",
        )
    )).all()
    assert len(delete_audits) == 1
    assert delete_audits[0].user_id == actor.id

    pulled = await client.post(f"{path}/sync-from-feishu")
    assert pulled.status_code == 200, pulled.text
    assert pulled.json()["data"]["created"] == 0
    assert delete.await_count == 2

    setting.enable_pull_from_feishu = False
    await db_session.flush()
    assert (await client.post(f"{path}/sync-from-feishu")).status_code == 409
    assert search.await_count == 2


@pytest.mark.asyncio
async def test_offboarding_delete_survives_rollback_and_absent_snapshot(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqlalchemy import func, select
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.modules.hr.offboarding_bitable import deliver_pending_offboarding_bitable
    from app.modules.hr.offboarding_delivery import (
        deliver_pending_offboarding_materials,
    )
    from app.platform.integrations.feishu.client import FeishuApiError

    connection = await db_session.connection()
    sessions = async_sessionmaker(
        bind=connection,
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    )
    removed_id = "rollback-deleted"
    retained = _feishu_row("unrelated-row", "保留记录", "KEEP-01", "合同到期")
    stale = _feishu_row(removed_id, "待删记录", "DEL-ROLLBACK", "辞职")
    search = AsyncMock(return_value=[retained])
    delete = AsyncMock(side_effect=[
        {"record_id": removed_id, "deleted": True},
        FeishuApiError(1254043, "RecordIdNotFound"),
    ])
    update = AsyncMock()
    monkeypatch.setattr(BitableClient, "search_records", search)
    monkeypatch.setattr(BitableClient, "delete_record", delete)
    monkeypatch.setattr(BitableClient, "update_record", update)
    monkeypatch.setattr(
        "app.modules.hr.service.get_hr_feishu_app_credentials",
        AsyncMock(return_value=("app_id", "app_secret")),
    )
    async with sessions() as writer:
        await _seed_entity_setting(writer)
        record = OffboardingRecord(
            name="待删记录",
            employee_number="DEL-ROLLBACK",
            offboarding_date=date(2023, 11, 15),
            feishu_record_id=removed_id,
            feishu_write_source_key=OFFBOARDING_SOURCE,
            feishu_create_attempt=None,
            feishu_write_pending=True,
            materials_delivery_pending=True,
        )
        writer.add(record)
        await writer.commit()
        record_id = record.id
        assert await writer.scalar(
            select(func.jsonb_typeof(OffboardingRecord.feishu_create_attempt)).where(
                OffboardingRecord.id == record_id
            )
        ) == "null"
        await OffboardingRecordService(writer).delete_record(record_id)
        delete.assert_awaited_once_with("tbl_off", removed_id)
        await writer.rollback()

    async with sessions() as replay:
        service = OffboardingRecordService(replay)
        stats = await service.sync_from_feishu()
        assert stats["deleted"] == 0
        search.return_value = [retained, stale]
        stats = await service.sync_from_feishu()
        assert stats["created"] == 0
        assert stats["updated"] == 1
        assert (
            await replay.scalars(select(OffboardingRecord.id).where(
                OffboardingRecord.feishu_record_id == removed_id,
                OffboardingRecord.feishu_write_source_key == OFFBOARDING_SOURCE,
            ))
        ).all() == [record_id]
        record = await replay.get(OffboardingRecord, record_id)
        assert record is not None
        assert record.feishu_delete_pending and not record.is_deleted

        setting = await replay.scalar(select(HrFeishuEntitySetting).where(
            HrFeishuEntitySetting.entity_code == "offboarding_record"
        ))
        assert setting is not None
        setting.base_table_id = "switched_before_retry"
        await replay.commit()
        await deliver_pending_offboarding_bitable(replay)
        await deliver_pending_offboarding_materials(replay)
        delete.assert_awaited_once()
        update.assert_not_awaited()
        await replay.refresh(record)
        assert record.feishu_delete_pending
        assert record.feishu_write_pending and record.materials_delivery_pending

        search.return_value = [_feishu_row(removed_id, "新表档案", "NEW-ID", "辞职")]
        assert (await service.sync_from_feishu())["created"] == 1
        other_source = feishu_table_key("test_app_token", "switched_before_retry")

        await replay.refresh(setting)
        setting.base_table_id = "tbl_off"
        await replay.commit()
        await deliver_pending_offboarding_bitable(replay)
        await replay.refresh(record)
        assert not record.feishu_delete_pending
        assert record.feishu_delete_confirmed and record.is_deleted
        assert not record.feishu_write_pending and not record.materials_delivery_pending
        search.return_value = [retained, stale]
        stats = await service.sync_from_feishu()
        assert stats["created"] == 0
        assert delete.await_count == 2
        other = await service.repo.get_by_feishu_record_id(
            removed_id, source_key=other_source
        )
        assert other is not None and other.name == "新表档案"


@pytest.mark.asyncio
async def test_offboarding_delete_queue_requires_a_resolved_target(
    db_session: AsyncSession,
) -> None:
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError, match="ck_hr_offboarding_pending_delete_target"):
        async with db_session.begin_nested():
            db_session.add(OffboardingRecord(
                name="未关联",
                offboarding_date=date(2023, 11, 15),
                feishu_record_id="unknown-table",
                feishu_delete_pending=True,
            ))
            await db_session.flush()


@pytest.mark.asyncio
async def test_offboarding_dedup_recovers_if_receipt_commit_and_keeper_are_lost(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.modules.hr.feishu.client import FeishuClient
    from app.modules.hr.offboarding_bitable import deliver_pending_offboarding_bitable
    from app.platform.integrations.feishu.client import FeishuApiError

    sessions = async_sessionmaker(
        bind=await db_session.connection(),
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    )
    auto = _feishu_row("dedup-auto", "回滚去重", "DEDUP-ROLLBACK", "自动转离职")
    keeper = _feishu_row("dedup-keep", "回滚去重", "DEDUP-ROLLBACK", "辞职")
    rows = {row["record_id"]: row for row in (auto, keeper)}
    search = AsyncMock(side_effect=lambda *_args, **_kwargs: list(rows.values()))
    monkeypatch.setattr(BitableClient, "search_records", search)
    monkeypatch.setattr(
        "app.modules.hr.service.get_hr_feishu_app_credentials",
        AsyncMock(return_value=("app_id", "app_secret")),
    )
    deleted: list[str] = []

    async def request(self, method, path, **_kwargs):
        rid = path.rsplit("/", 1)[1]
        if method == "GET":
            if rid not in rows:
                raise FeishuApiError(1254043, "RecordIdNotFound")
            return {"record": rows[rid]}
        assert method == "DELETE"
        assert rid == "dedup-auto"
        deleted.append(rid)
        rows.pop(rid)
        return {"record_id": rid, "deleted": True}

    monkeypatch.setattr(FeishuClient, "request", request)
    async with sessions() as writer:
        await _seed_entity_setting(writer)
        writer.add(_verified_auto_record(
            feishu_record_id="dedup-auto",
            name="回滚去重",
            employee_number="DEDUP-ROLLBACK",
            offboarding_date=date(2023, 11, 15),
        ))
        await writer.commit()
        commit = writer.commit

        async def fail_after_remote_delete():
            if deleted:
                raise RuntimeError("simulated database commit failure")
            await commit()

        monkeypatch.setattr(writer, "commit", fail_after_remote_delete)
        with pytest.raises(RuntimeError, match="simulated database commit failure"):
            await OffboardingRecordService(writer).sync_from_feishu()
        assert deleted == ["dedup-auto"]
        await writer.rollback()

    rows.pop("dedup-keep")
    async with sessions() as recovery:
        svc = OffboardingRecordService(recovery)
        original = await svc.repo.get_by_feishu_record_id(
            "dedup-auto", source_key=OFFBOARDING_SOURCE,
        )
        assert original is not None and original.feishu_delete_pending
        assert original.feishu_delete_keeper_id is not None
        await deliver_pending_offboarding_bitable(recovery)
        await recovery.refresh(original)
        assert original.feishu_delete_confirmed and original.is_deleted
        assert not original.feishu_delete_pending
        assert original.feishu_delete_keeper_id is not None
        rows["dedup-auto"] = auto
        stats = await svc.sync_from_feishu()
        assert stats["created"] == stats["updated"] == 0
        assert deleted == ["dedup-auto"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "changed",
    ["keeper_missing", "target_changed", "invalid_reply", "manual_delete"],
)
async def test_offboarding_dedup_keeps_both_rows_when_target_or_keeper_drifts(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, changed: str,
) -> None:
    from app.modules.hr.feishu.client import FeishuClient
    from app.modules.hr.offboarding_bitable import deliver_pending_offboarding_bitable
    from app.platform.integrations.feishu.client import FeishuApiError

    await _seed_entity_setting(db_session)
    auto = _feishu_row("drift-auto", "重试记录", "DEDUP-DRIFT", "自动转离职")
    keeper = _feishu_row("drift-keeper", "重试记录", "DEDUP-DRIFT", "辞职")
    db_session.add(_verified_auto_record(
        feishu_record_id="drift-auto",
        name="重试记录",
        employee_number="DEDUP-DRIFT",
        offboarding_date=date(2023, 11, 15),
    ))
    rows = [auto, keeper]
    search = AsyncMock(side_effect=lambda *_args, **_kwargs: rows)
    monkeypatch.setattr(BitableClient, "search_records", search)
    monkeypatch.setattr(
        "app.modules.hr.service.get_hr_feishu_app_credentials",
        AsyncMock(return_value=("app_id", "app_secret")),
    )
    deleted: list[str] = []
    drift = True

    async def request(_client, method, path, **_kwargs):
        rid = path.rsplit("/", 1)[1]
        if method == "DELETE":
            deleted.append(rid)
            return {"record_id": rid, "deleted": True}
        assert method == "GET"
        if rid == "drift-keeper":
            if drift and changed in {"keeper_missing", "manual_delete"}:
                raise FeishuApiError(1254043, "RecordIdNotFound")
            return {"record": keeper}
        assert rid == "drift-auto"
        if drift and changed == "invalid_reply":
            return {"record": {"record_id": "different", "fields": auto["fields"]}}
        if drift and changed == "target_changed":
            fields = {**auto["fields"], "最后工作日": "2025-01-01"}
            return {"record": {**auto, "fields": fields}}
        return {"record": auto}

    monkeypatch.setattr(FeishuClient, "request", request)
    svc = OffboardingRecordService(db_session)
    stats = await svc.sync_from_feishu()
    assert stats["failed"] == 1 and stats["dedup_deleted"] == 0
    assert deleted == []
    saved_auto = await svc.repo.get_by_feishu_record_id(
        "drift-auto", source_key=OFFBOARDING_SOURCE,
    )
    saved_keeper = await svc.repo.get_by_feishu_record_id(
        "drift-keeper", source_key=OFFBOARDING_SOURCE,
    )
    assert saved_auto is not None and saved_keeper is not None
    assert saved_auto.feishu_delete_pending
    assert saved_auto.feishu_delete_keeper_id == saved_keeper.id
    rows = [auto, _feishu_row("unrelated", "页内其他员工", "OTHER", "辞职")]
    stats = await svc.sync_from_feishu()
    assert stats["deleted"] == stats["dedup_deleted"] == 0
    assert deleted == []
    await db_session.refresh(saved_keeper)
    assert not saved_keeper.is_deleted

    if changed == "manual_delete":
        await svc.delete_record(saved_auto.id)
    else:
        drift = False
        await deliver_pending_offboarding_bitable(db_session)
    await db_session.refresh(saved_auto)
    assert saved_auto.feishu_delete_confirmed and saved_auto.is_deleted
    assert (saved_auto.feishu_delete_keeper_id is None) == (changed == "manual_delete")
    assert deleted == ["drift-auto"]


@pytest.mark.asyncio
async def test_offboarding_dedup_accepts_a_local_manual_keeper(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _seed_entity_setting(db_session)
    keeper = OffboardingRecord(
        name="本地保留",
        employee_number="KEEP-LOCAL",
        offboarding_date=date(2023, 11, 15),
        reason="人工登记",
    )
    db_session.add(keeper)
    db_session.add(_verified_auto_record(
        feishu_record_id="remote-auto",
        name="本地保留",
        employee_number="KEEP-LOCAL",
        offboarding_date=date(2023, 11, 15),
    ))
    await db_session.flush()
    rows = [_feishu_row("remote-auto", "本地保留", "KEEP-LOCAL", "自动转离职")]
    _mock_dedup_target_reads(monkeypatch, rows)
    monkeypatch.setattr(BitableClient, "search_records", AsyncMock(return_value=rows))
    delete = AsyncMock(return_value={"record_id": "remote-auto", "deleted": True})
    monkeypatch.setattr(BitableClient, "delete_record", delete)
    monkeypatch.setattr(
        "app.modules.hr.service.get_hr_feishu_app_credentials",
        AsyncMock(return_value=("app_id", "app_secret")),
    )
    svc = OffboardingRecordService(db_session)
    stats = await svc.sync_from_feishu()
    assert stats["failed"] == 0 and stats["dedup_deleted"] == 1
    tombstone = await svc.repo.get_by_feishu_record_id(
        "remote-auto", source_key=OFFBOARDING_SOURCE, include_confirmed_deletes=True,
    )
    assert tombstone is not None and tombstone.feishu_delete_keeper_id == keeper.id
    assert tombstone.feishu_delete_confirmed and not keeper.is_deleted
    delete.assert_awaited_once_with("tbl_off", "remote-auto")


@pytest.mark.asyncio
async def test_sync_dedup_deletes_auto_record_keeps_manual(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """端到端回归：账号冻结自动建档（含推送飞书行）后 HR 又手动补录一行，
    同步时应删除自动生成的那条（本地 + 飞书行），保留手动录入。"""
    from sqlalchemy import select

    db_session.add(
        _verified_auto_record(
            feishu_record_id="rec_auto",
            name="重复甲",
            employee_number="2001",
            status="离职",
            offboarding_date=date(2023, 11, 15),
            offboarding_type="其他",
            reason="飞书账号冻结/暂停使用，自动转离职",
        )
    )
    await db_session.flush()

    rows = [
        _feishu_row(
            "rec_auto",
            "重复甲",
            "2001",
            "飞书账号冻结/暂停使用，自动转离职",
        ),
        _feishu_row("rec_manual", "重复甲", "2001", "合同到期"),
    ]
    _mock_dedup_target_reads(monkeypatch, rows)

    async def fake_search_records(self, table_id: str, **kwargs):
        return rows

    delete_calls: list[tuple[str, str]] = []

    async def fake_delete_record(self, table_id: str, record_id: str) -> dict:
        delete_calls.append((table_id, record_id))
        return {"record_id": record_id, "deleted": True}

    monkeypatch.setattr(BitableClient, "search_records", fake_search_records)
    monkeypatch.setattr(BitableClient, "delete_record", fake_delete_record)
    monkeypatch.setattr(
        "app.modules.hr.service.get_hr_feishu_app_credentials",
        AsyncMock(return_value=("app_id", "app_secret")),
    )
    await _seed_entity_setting(db_session)

    svc = OffboardingRecordService(db_session)
    stats = await svc.sync_from_feishu()
    assert stats["created"] == 1  # 手动行落库
    assert stats["dedup_deleted"] == 1
    # 飞书 Base 中系统推的行被删除（否则下次同步又会按 record_id 生成回来）
    assert delete_calls == [("tbl_off", "rec_auto")]
    auto_rec = await svc.repo.get_by_feishu_record_id(
        "rec_auto", source_key=OFFBOARDING_SOURCE
    )
    assert auto_rec is None  # 已软删，get 过滤 is_deleted
    manual_rec = (
        (
            await db_session.execute(
                select(OffboardingRecord).where(
                    OffboardingRecord.feishu_record_id == "rec_manual"
                )
            )
        )
        .scalars()
        .one()
    )
    assert manual_rec.is_deleted is False
    assert manual_rec.reason == "合同到期"


@pytest.mark.asyncio
async def test_sync_dedup_noop_without_duplicates(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """无同工号同名重复时：不调飞书删行、不去重计数。"""
    rows = [
        _feishu_row("rec_a", "无重甲", "3001", "辞职"),
        _feishu_row("rec_b", "无重乙", "3002", "辞职"),
    ]

    async def fake_search_records(self, table_id: str, **kwargs):
        return rows

    delete_calls: list[tuple[str, str]] = []

    async def fake_delete_record(self, table_id: str, record_id: str) -> dict:
        delete_calls.append((table_id, record_id))
        return {"record_id": record_id, "deleted": True}

    monkeypatch.setattr(BitableClient, "search_records", fake_search_records)
    monkeypatch.setattr(BitableClient, "delete_record", fake_delete_record)
    monkeypatch.setattr(
        "app.modules.hr.service.get_hr_feishu_app_credentials",
        AsyncMock(return_value=("app_id", "app_secret")),
    )
    await _seed_entity_setting(db_session)

    svc = OffboardingRecordService(db_session)
    stats = await svc.sync_from_feishu()
    assert stats["created"] == 2
    assert stats["dedup_deleted"] == 0
    assert delete_calls == []


@pytest.mark.asyncio
async def test_sync_dedup_feishu_delete_failure_retries_next_round(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """飞书删行失败：本地本轮不删（避免下轮按 record_id 复活），计失败。"""
    db_session.add(
        _verified_auto_record(
            feishu_record_id="rec_auto_fail",
            name="失败甲",
            employee_number="4001",
            status="离职",
            offboarding_date=date(2023, 11, 15),
            reason="飞书账号状态变更离职，自动转离职",
        )
    )
    await db_session.flush()

    rows = [
        _feishu_row(
            "rec_auto_fail",
            "失败甲",
            "4001",
            "飞书账号状态变更离职，自动转离职",
        ),
        _feishu_row("rec_manual_fail", "失败甲", "4001", "辞职"),
    ]
    _mock_dedup_target_reads(monkeypatch, rows)

    async def fake_search_records(self, table_id: str, **kwargs):
        return rows

    async def fake_delete_record(self, table_id: str, record_id: str) -> None:
        raise RuntimeError("飞书接口超时")

    monkeypatch.setattr(BitableClient, "search_records", fake_search_records)
    monkeypatch.setattr(BitableClient, "delete_record", fake_delete_record)
    monkeypatch.setattr(
        "app.modules.hr.service.get_hr_feishu_app_credentials",
        AsyncMock(return_value=("app_id", "app_secret")),
    )
    await _seed_entity_setting(db_session)

    svc = OffboardingRecordService(db_session)
    stats = await svc.sync_from_feishu()
    assert stats["failed"] == stats["dedup_pending"] == 1
    assert stats["row_failed"] == 0
    assert stats["reconciliation"] == "applied"
    assert stats["dedup_deleted"] == 0
    auto_rec = await svc.repo.get_by_feishu_record_id(
        "rec_auto_fail", source_key=OFFBOARDING_SOURCE
    )
    assert auto_rec is not None  # 本轮保留，下次同步重试


@pytest.mark.asyncio
async def test_sync_dedup_auto_record_without_feishu_row(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """自动记录无 feishu_record_id（推送飞书失败场景）：仅本地软删。"""
    db_session.add(
        _verified_auto_record(
            name="无推甲",
            employee_number="5001",
            status="离职",
            offboarding_date=date(2023, 11, 15),
            reason="飞书账号冻结/暂停使用，自动转离职",
        )
    )
    await db_session.flush()

    rows = [_feishu_row("rec_manual_nofei", "无推甲", "5001", "辞退")]

    async def fake_search_records(self, table_id: str, **kwargs):
        return rows

    delete_calls: list[tuple[str, str]] = []

    async def fake_delete_record(self, table_id: str, record_id: str) -> dict:
        delete_calls.append((table_id, record_id))
        return {"record_id": record_id, "deleted": True}

    monkeypatch.setattr(BitableClient, "search_records", fake_search_records)
    monkeypatch.setattr(BitableClient, "delete_record", fake_delete_record)
    monkeypatch.setattr(
        "app.modules.hr.service.get_hr_feishu_app_credentials",
        AsyncMock(return_value=("app_id", "app_secret")),
    )
    await _seed_entity_setting(db_session)

    svc = OffboardingRecordService(db_session)
    stats = await svc.sync_from_feishu()
    assert stats["dedup_deleted"] == 1
    assert delete_calls == []
    from sqlalchemy import select

    auto_rec = (
        (
            await db_session.execute(
                select(OffboardingRecord).where(
                    OffboardingRecord.employee_number == "5001",
                    OffboardingRecord.feishu_record_id.is_(None),
                )
            )
        )
        .scalars()
        .one()
    )
    assert auto_rec.is_deleted is True


@pytest.mark.asyncio
async def test_sync_dedup_skips_records_without_employee_number(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """手动行未填工号：不参与匹配，宁漏删不误删，自动记录保留。"""
    db_session.add(
        _verified_auto_record(
            feishu_record_id="rec_auto_noemp",
            name="空号甲",
            employee_number="6001",
            status="离职",
            offboarding_date=date(2023, 11, 15),
            reason="飞书账号冻结/暂停使用，自动转离职",
        )
    )
    await db_session.flush()

    rows = [
        _feishu_row(
            "rec_auto_noemp",
            "空号甲",
            "6001",
            "飞书账号冻结/暂停使用，自动转离职",
        ),
        {
            # HR 手动录入但漏填工号
            "record_id": "rec_manual_noemp",
            "fields": {
                "姓名": "空号甲",
                "在职状态": "离职",
                "最后工作日": 1700000000000,
                "离职原因": "辞职",
            },
        },
    ]

    async def fake_search_records(self, table_id: str, **kwargs):
        return rows

    delete_calls: list[tuple[str, str]] = []

    async def fake_delete_record(self, table_id: str, record_id: str) -> dict:
        delete_calls.append((table_id, record_id))
        return {"record_id": record_id, "deleted": True}

    monkeypatch.setattr(BitableClient, "search_records", fake_search_records)
    monkeypatch.setattr(BitableClient, "delete_record", fake_delete_record)
    monkeypatch.setattr(
        "app.modules.hr.service.get_hr_feishu_app_credentials",
        AsyncMock(return_value=("app_id", "app_secret")),
    )
    await _seed_entity_setting(db_session)

    svc = OffboardingRecordService(db_session)
    stats = await svc.sync_from_feishu()
    assert stats["created"] == 1
    assert stats["dedup_deleted"] == 0
    assert delete_calls == []
    auto_rec = await svc.repo.get_by_feishu_record_id(
        "rec_auto_noemp", source_key=OFFBOARDING_SOURCE
    )
    assert auto_rec is not None


@pytest.mark.asyncio
async def test_sync_dedup_all_auto_group_keeps_oldest(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """全是自动记录的历史重复（重复冻结等）：保留最早一条，删其余。"""
    from datetime import datetime

    db_session.add(
        _verified_auto_record(
            feishu_record_id="rec_auto_old",
            name="双冻甲",
            employee_number="7001",
            status="离职",
            offboarding_date=date(2023, 11, 15),
            reason="飞书账号冻结/暂停使用，自动转离职",
            created_at=datetime(2026, 1, 1, 8, 0, 0),
        )
    )
    db_session.add(
        _verified_auto_record(
            feishu_record_id="rec_auto_new",
            name="双冻甲",
            employee_number="7001",
            status="离职",
            offboarding_date=date(2023, 11, 15),
            reason="飞书账号冻结/暂停使用，自动转离职",
            created_at=datetime(2026, 8, 1, 8, 0, 0),
        )
    )
    await db_session.flush()

    rows = [
        _feishu_row(
            "rec_auto_old",
            "双冻甲",
            "7001",
            "飞书账号冻结/暂停使用，自动转离职",
        ),
        _feishu_row(
            "rec_auto_new",
            "双冻甲",
            "7001",
            "飞书账号冻结/暂停使用，自动转离职",
        ),
    ]
    _mock_dedup_target_reads(monkeypatch, rows)

    async def fake_search_records(self, table_id: str, **kwargs):
        return rows

    delete_calls: list[tuple[str, str]] = []

    async def fake_delete_record(self, table_id: str, record_id: str) -> dict:
        delete_calls.append((table_id, record_id))
        return {"record_id": record_id, "deleted": True}

    monkeypatch.setattr(BitableClient, "search_records", fake_search_records)
    monkeypatch.setattr(BitableClient, "delete_record", fake_delete_record)
    monkeypatch.setattr(
        "app.modules.hr.service.get_hr_feishu_app_credentials",
        AsyncMock(return_value=("app_id", "app_secret")),
    )
    await _seed_entity_setting(db_session)

    svc = OffboardingRecordService(db_session)
    stats = await svc.sync_from_feishu()
    assert stats["dedup_deleted"] == 1
    assert delete_calls == [("tbl_off", "rec_auto_new")]
    assert await svc.repo.get_by_feishu_record_id(
        "rec_auto_old", source_key=OFFBOARDING_SOURCE
    ) is not None
    assert await svc.repo.get_by_feishu_record_id(
        "rec_auto_new", source_key=OFFBOARDING_SOURCE
    ) is None


# ─── _auto_offboard 防重守卫 ───


async def _patch_auto_offboard_externals(
    monkeypatch: pytest.MonkeyPatch,
) -> list[str]:
    """隔离 _auto_offboard 的飞书外呼：档案删行调用被收集，其余 mock 掉。"""
    from types import SimpleNamespace

    deleted_calls: list[str] = []

    async def record_retirement(_service, employee) -> None:
        deleted_calls.append(employee.employee_number)

    async def fake_pair(self):
        return None

    monkeypatch.setattr(
        "app.modules.hr.service.EmployeeService.queue_feishu_retirement",
        record_retirement,
    )
    monkeypatch.setattr(OffboardingRecordService, "_get_offboarding_bitable", fake_pair)
    monkeypatch.setattr(
        "app.modules.hr.feishu_settings_service.get_hr_feishu_app_credentials",
        AsyncMock(return_value=(None, None)),
    )
    monkeypatch.setattr(
        "app.modules.hr.service.get_hr_feishu_app_credentials",
        AsyncMock(return_value=(None, None)),
    )
    # 工号前缀校验与本地环境配置解耦
    monkeypatch.setattr(
        "app.modules.hr.feishu_member_offboarding.get_settings",
        lambda: SimpleNamespace(HR_FEISHU_MEMBER_EMPLOYEE_NO_PREFIX=""),
    )
    return deleted_calls


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "delivery",
    ["created", "matched", "receipt_lost", "employment_conflict", "identity_changed"],
)
async def test_offboarding_contact_origin_requires_a_confirmed_bitable_create(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, delivery: str,
) -> None:
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.modules.hr.feishu_member_offboarding import (
        process_pending_offboarding_events,
    )
    from app.modules.hr.models import Employee, HrFeishuOffboardingEvent
    from app.modules.hr.offboarding_bitable import deliver_pending_offboarding_bitable
    from app.modules.hr.service import EmployeeService

    sessions = async_sessionmaker(
        bind=await db_session.connection(),
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    )
    employee_number = "8123459"
    remote = _feishu_row("event-row", "系统离职", employee_number, "人工登记")
    remote["fields"]["备注"] = "人工保留说明"
    if delivery == "employment_conflict":
        remote["fields"]["入职日期"] = "2021-01-01"
    cannot_adopt = delivery in {"employment_conflict", "identity_changed"}
    rows = [remote] if delivery == "matched" or cannot_adopt else []

    async def create_record(table_id, fields, *, client_token):
        assert table_id == "tbl_off" and client_token
        rows.append({"record_id": remote["record_id"], "fields": fields})
        if delivery == "receipt_lost":
            raise TimeoutError("synthetic lost receipt")
        return rows[0]

    create = AsyncMock(side_effect=create_record)
    update = AsyncMock(return_value={"record_id": "event-row"})
    delete = AsyncMock(return_value={"record_id": "event-row", "deleted": True})
    monkeypatch.setattr(BitableClient, "create_record", create)
    monkeypatch.setattr(BitableClient, "update_record", update)
    monkeypatch.setattr(BitableClient, "delete_record", delete)
    monkeypatch.setattr(BitableClient, "search_records", AsyncMock(return_value=rows))
    _mock_dedup_target_reads(monkeypatch, rows)
    if delivery == "identity_changed":
        monkeypatch.setattr(
            BitableClient,
            "get_record",
            AsyncMock(return_value={
                **remote, "fields": {**remote["fields"], "姓名": "已更正身份"},
            }),
        )
    monkeypatch.setattr(EmployeeService, "queue_feishu_retirement", AsyncMock())
    monkeypatch.setattr(
        "app.modules.hr.feishu_member_offboarding.get_settings",
        lambda: SimpleNamespace(HR_FEISHU_MEMBER_EMPLOYEE_NO_PREFIX=""),
    )
    monkeypatch.setattr(
        "app.modules.hr.service.get_hr_feishu_app_credentials",
        AsyncMock(return_value=("app_id", "app_secret")),
    )
    async with sessions() as db:
        await _seed_entity_setting(db)
        employee = Employee(
            name="系统离职",
            employee_number=employee_number,
            department="生产部",
            position="操作工",
            hire_date=date(2020, 1, 1),
            status="在职",
        )
        db.add(employee)
        await db.flush()
        event = HrFeishuOffboardingEvent(
            contact_open_id="ou_origin_fixture",
            employee_id=employee.id,
            employee_number=employee.employee_number,
            account_status="4",
            occurred_at=datetime(2023, 11, 15, 12, tzinfo=UTC),
        )
        db.add(event)
        await db.commit()
        number = employee.employee_number
        query = select(OffboardingRecord).where(
            OffboardingRecord.employee_number == number,
        )
        await process_pending_offboarding_events(db)
        assert event.state == "completed"
        await deliver_pending_offboarding_bitable(db)
        if delivery == "receipt_lost":
            rows[0]["fields"]["备注"] = "人工保留说明"
            await deliver_pending_offboarding_bitable(db)
        saved = await db.scalar(query)
        assert saved is not None
        assert saved.record_origin == OffboardingOrigin.CONTACT_EVENT
        update.assert_not_awaited()
        if cannot_adopt:
            assert saved.feishu_record_id is None and saved.feishu_write_pending
            create.assert_not_awaited()
            return
        assert saved.feishu_record_id == "event-row" and not saved.feishu_write_pending
        assert saved.feishu_created_by_dazah == (delivery == "created")
        assert create.await_count == (delivery != "matched")
        if delivery == "matched":
            assert rows[0]["fields"]["离职原因"] == "人工登记"

        rows[0]["fields"]["离职原因"] = "人工更正描述"
        rows.append(_feishu_row("manual-second", "系统离职", number, "合同到期"))
        stats = await OffboardingRecordService(db).sync_from_feishu()
        assert stats["failed"] == 0
        assert stats["dedup_deleted"] == (delivery == "created")
        assert delete.await_count == (delivery == "created")
        await db.refresh(saved)
        assert saved.reason == "人工更正描述"
        if delivery != "created":
            assert saved.notes == "人工保留说明"
        assert saved.is_deleted == (delivery == "created")


@pytest.mark.asyncio
@pytest.mark.parametrize("write_pending", [False, True])
async def test_auto_offboard_skips_creating_when_record_exists(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, write_pending: bool,
) -> None:
    """同工号同名已有离职记录（HR 手动录入）：跳过自动建档，
    但员工档案转离职/软删/飞书档案删行联动照常执行。"""
    from sqlalchemy import func, select

    from app.modules.hr.feishu_member_offboarding import auto_offboard
    from app.modules.hr.models import Employee

    deleted_calls = await _patch_auto_offboard_externals(monkeypatch)

    emp = Employee(
        name="守卫甲",
        employee_number="1127001",
        department="生产部",
        position="操作工",
        hire_date=date(2020, 1, 1),
        status="在职",
    )
    db_session.add(emp)
    await db_session.flush()
    db_session.add(
        OffboardingRecord(
            name="守卫甲",
            employee_number="1127001",
            status="离职",
            offboarding_date=date(2026, 9, 1),
            reason="合同到期",
            record_origin=OffboardingOrigin.LOCAL,
            feishu_record_id="rec_manual",
            feishu_write_source_key=OFFBOARDING_SOURCE,
            feishu_write_pending=write_pending,
        )
    )
    await db_session.flush()

    await auto_offboard(
        db_session, employee_id=emp.id, employee_number="1127001",
        account_status="4", change_at=None,
    )

    total = (
        await db_session.execute(
            select(func.count())
            .select_from(OffboardingRecord)
            .where(
                OffboardingRecord.employee_number == "1127001",
                OffboardingRecord.is_deleted.is_(False),
            )
        )
    ).scalar()
    assert total == 1  # 未新建，仍是 HR 手动那条
    departure = await db_session.scalar(
        select(OffboardingRecord).where(
            OffboardingRecord.employee_number == "1127001"
        )
    )
    assert departure is not None and departure.record_origin == OffboardingOrigin.LOCAL
    assert departure.feishu_write_pending is write_pending
    refreshed = await db_session.get(Employee, emp.id)
    assert refreshed.status == "离职"
    assert refreshed.is_deleted is True
    assert deleted_calls == ["1127001"]


@pytest.mark.asyncio
@pytest.mark.parametrize("existing_status", ["在职", "离职"])
async def test_auto_offboard_creates_when_no_existing_record(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, existing_status: str,
) -> None:
    """无已有离职记录：正常自动建档（冻结 → 其他/固定原因），档案联动照常。"""
    from sqlalchemy import select

    from app.modules.hr.feishu_member_offboarding import auto_offboard
    from app.modules.hr.models import Employee

    deleted_calls = await _patch_auto_offboard_externals(monkeypatch)

    emp = Employee(
        name="建档乙",
        employee_number="1127002",
        department="生产部",
        position="操作工",
        hire_date=date(2020, 1, 1),
        status=existing_status,
    )
    db_session.add(emp)
    await db_session.flush()

    await auto_offboard(
        db_session, employee_id=emp.id, employee_number="1127002",
        account_status="4", change_at=None,
    )
    await auto_offboard(
        db_session, employee_id=emp.id, employee_number="1127002",
        account_status="4", change_at=None,
    )

    rec = (
        (
            await db_session.execute(
                select(OffboardingRecord).where(
                    OffboardingRecord.employee_number == "1127002",
                    OffboardingRecord.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .one()
    )
    assert rec.name == "建档乙"
    assert rec.offboarding_type == "其他"
    assert "自动转离职" in rec.reason
    assert rec.record_origin == OffboardingOrigin.CONTACT_EVENT
    assert rec.status == "离职"
    refreshed = await db_session.get(Employee, emp.id)
    assert refreshed.status == "离职"
    assert refreshed.is_deleted is True
    assert deleted_calls == ["1127002"]


@pytest.mark.asyncio
async def test_employee_approval_waits_for_an_in_progress_departure(
    mirror_session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    from uuid import uuid4

    from sqlalchemy import delete, text

    from app.core.exceptions import NotFoundException
    from app.modules.hr.feishu_member_offboarding import auto_offboard
    from app.modules.hr.models import Employee
    from app.modules.hr.service import EmployeeService

    employee_id = uuid4()
    number = f"T-{employee_id.hex[:12]}"
    await _patch_auto_offboard_externals(monkeypatch)
    async with mirror_session_factory() as seed:
        seed.add(
            Employee(
                id=employee_id,
                employee_number=number,
                name="并发员工",
                department="生产部",
                position="操作员",
                hire_date=date(2020, 1, 1),
                status="待审批",
            )
        )
        await seed.commit()

    try:
        async with (
            mirror_session_factory() as writer,
            mirror_session_factory() as approval,
            mirror_session_factory() as observer,
        ):
            await auto_offboard(
                writer, employee_id=employee_id, employee_number=number,
                account_status="4", change_at=None,
            )
            employee_service = EmployeeService(approval)
            push = AsyncMock()
            monkeypatch.setattr(employee_service, "sync_saved_employee", push)
            pid = await approval.scalar(text("SELECT pg_backend_pid()"))
            pending = asyncio.create_task(employee_service.approve_employee(number))
            try:
                async with asyncio.timeout(5):
                    while not await observer.scalar(
                        text("SELECT cardinality(pg_blocking_pids(:pid))"), {"pid": pid}
                    ):
                        assert not pending.done()
                        await asyncio.sleep(0.01)
                await writer.commit()
                with pytest.raises(NotFoundException):
                    await asyncio.wait_for(pending, timeout=5)
                push.assert_not_awaited()
                employee = await observer.get(Employee, employee_id)
                assert employee is not None and employee.is_deleted
                assert employee.status == "离职"
            finally:
                if not pending.done():
                    pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)
    finally:
        async with mirror_session_factory() as cleanup:
            await cleanup.execute(
                delete(OffboardingRecord).where(
                    OffboardingRecord.employee_id == employee_id
                )
            )
            await cleanup.execute(delete(Employee).where(Employee.id == employee_id))
            await cleanup.commit()




@pytest.mark.asyncio
async def test_sync_accepts_long_qualification_type(
    db_session: AsyncSession, mock_feishu, monkeypatch: pytest.MonkeyPatch
) -> None:
    """职称自由文本可超过32字（生产曾因 VARCHAR(32) 逐条回拉失败），放宽后整批成功。"""
    long_title = "机械工程师、二级建造师（机电、市政）、智慧消防工程师、发明专利证书"
    assert 32 < len(long_title) <= 64

    async def fake_long_records(self, table_id: str, **kwargs):
        return [
            {
                "record_id": "rec_long_title",
                "fields": {
                    "姓名": "王五",
                    "工号": 1003,
                    "在职状态": "离职",
                    "最后工作日": 1700000000000,
                    "职称": long_title,
                },
            }
        ]

    monkeypatch.setattr(BitableClient, "search_records", fake_long_records)
    await _seed_entity_setting(db_session)
    svc = OffboardingRecordService(db_session)
    stats = await svc.sync_from_feishu()

    assert stats["failed"] == 0
    assert stats["created"] == 1
    rec = await svc.repo.get_by_feishu_record_id(
        "rec_long_title", source_key=OFFBOARDING_SOURCE
    )
    assert rec is not None
    assert rec.qualification_type == long_title
