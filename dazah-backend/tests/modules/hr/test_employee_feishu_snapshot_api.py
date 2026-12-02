from datetime import date
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from httpx import AsyncClient, ReadTimeout
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.main import app
from app.modules.hr.feishu.bitable import feishu_record_key, feishu_table_key
from app.modules.hr.feishu.client import FeishuClient
from app.modules.hr.models import Employee, HrFeishuEntitySetting, OffboardingRecord
from app.modules.hr.service import EmployeeService
from app.platform.identity.data_scope import DepartmentScope
from app.platform.integrations.feishu.client import FeishuApiError


@pytest.fixture
async def employee_feishu_source(db_session, monkeypatch):
    setting = await db_session.scalar(
        select(HrFeishuEntitySetting).where(
            HrFeishuEntitySetting.entity_code == "employee"
        )
    )
    if setting is None:
        setting = HrFeishuEntitySetting(
            entity_code="employee", entity_name="员工档案", entity_group="测试"
        )
        db_session.add(setting)
    setting.app_token = "test-app"
    setting.base_table_id = "test-roster"
    setting.is_enabled = True
    setting.enable_pull_from_feishu = True
    await db_session.flush()
    monkeypatch.setattr(db_session, "commit", db_session.flush)
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db_session)
    monkeypatch.setattr(
        "app.modules.hr.service.get_hr_feishu_app_credentials",
        AsyncMock(return_value=("test-app-id", "test-app-secret")),
    )
    monkeypatch.setattr(
        "app.modules.hr.api.employee_page_scope",
        AsyncMock(return_value=DepartmentScope(is_all=True)),
    )
    return setting


def _employee(number: str | None, remote_id: str | None) -> Employee:
    return Employee(
        employee_number=number,
        name="员工档案",
        department="测试部门",
        position="操作员",
        hire_date=date(2020, 1, 1),
        status="在职",
        feishu_record_id=remote_id,
        feishu_source_key=feishu_table_key("test-app", "test-roster")
        if remote_id
        else None,
    )


def _remote(number: str, remote_id: str) -> dict:
    return {
        "record_id": remote_id,
        "fields": {
            "工号": number,
            "姓名": "飞书档案",
            "部门": "测试部门",
            "职位": "操作员",
            "在职状态": "在职",
            "进厂时间": 1_577_836_800_000,
        },
    }


@pytest.mark.asyncio
async def test_offboarding_queues_feishu_cleanup_without_calling_remote(
    db_session: AsyncSession,
    monkeypatch,
    employee_feishu_source,
) -> None:
    employee_feishu_source.enable_push_to_feishu = True
    employee = _employee("CLEANUP-OLD", "rec-cleanup-old")
    employee.is_deleted = True
    employee.status = "离职"
    db_session.add(employee)
    await db_session.flush()
    request = AsyncMock(side_effect=ReadTimeout("synthetic timeout"))
    monkeypatch.setattr(FeishuClient, "request", request)

    await EmployeeService(db_session).queue_feishu_retirement(employee)

    request.assert_not_awaited()
    assert employee.feishu_retired_record_key
    assert employee.feishu_retirement_pending


@pytest.mark.asyncio
@pytest.mark.parametrize("retry", ["same_table", "switch_table", "claimed", "missing"])
async def test_cleanup_reuses_only_the_original_retired_record(
    db_session: AsyncSession, monkeypatch, employee_feishu_source, retry: str
) -> None:
    from app.modules.hr.employee_retirement import deliver_pending_employee_retirements

    employee_feishu_source.enable_push_to_feishu = True
    await db_session.flush()
    async with AsyncSession(
        bind=await db_session.connection(),
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    ) as db:
        old = _employee("CLEANUP-RETRY", "rec-cleanup-original")
        old.is_deleted = True
        old.status = "离职"
        db.add(old)
        await db.flush()
        employee_id = old.id
        request = AsyncMock(side_effect=ReadTimeout("synthetic private diagnostic"))
        monkeypatch.setattr(FeishuClient, "request", request)
        await EmployeeService(db).queue_feishu_retirement(old)
        await db.commit()
        request.assert_not_awaited()

        await deliver_pending_employee_retirements(db)
        await db.refresh(old)
        assert old.feishu_retirement_pending and old.is_deleted
        request.assert_awaited_once()
        [method, path] = request.call_args.args
        assert method == "DELETE" and path.endswith("/rec-cleanup-original")
        old_key = old.feishu_retired_record_key

        if retry == "switch_table":
            setting = await db.get(HrFeishuEntitySetting, employee_feishu_source.id)
            assert setting is not None
            setting.base_table_id = "new-roster"
            await db.commit()
            await deliver_pending_employee_retirements(db)
            await db.refresh(old)
            assert old.feishu_retirement_pending
            request.assert_awaited_once()
            setting.base_table_id = "test-roster"
        successor = _employee(
            "CLEANUP-RETRY",
            "rec-cleanup-original" if retry == "claimed" else "rec-current-hire",
        )
        db.add(successor)
        await db.commit()

        request.side_effect = None
        request.return_value = {"record_id": "different-record", "deleted": True}
        await deliver_pending_employee_retirements(db)
        await db.refresh(old)
        if retry == "claimed":
            assert not old.feishu_retirement_pending
            assert old.feishu_retired_record_key is None
            request.assert_awaited_once()
        else:
            assert old.feishu_retirement_pending
            if retry == "missing":
                request.side_effect = FeishuApiError(
                    1254043, "synthetic private diagnostic"
                )
            else:
                request.return_value = {
                    "record_id": "rec-cleanup-original",
                    "deleted": True,
                }
            await deliver_pending_employee_retirements(db)
            await db.refresh(old)
            assert not old.feishu_retirement_pending
            assert old.feishu_retired_record_key == old_key
            assert request.await_count == 3
            assert all(call.args == (method, path) for call in request.await_args_list)
        await db.refresh(successor)
        assert not successor.is_deleted
        assert old.id == employee_id


@pytest.mark.asyncio
async def test_unlinked_retirement_does_not_let_rehire_adopt_the_old_record(
    client: AsyncClient, db_session: AsyncSession, monkeypatch, employee_feishu_source
) -> None:
    employee_feishu_source.enable_push_to_feishu = True
    old = _employee("RETIRE-LOOKUP", None)
    old.is_deleted = True
    old.status = "离职"
    db_session.add(old)
    await db_session.flush()
    await EmployeeService(db_session).queue_feishu_retirement(old)
    assert old.feishu_retirement_source_key

    current = _employee("RETIRE-LOOKUP", None)
    current.hire_date = date(2026, 6, 1)
    db_session.add(current)
    await db_session.flush()
    stale = _remote("RETIRE-LOOKUP", "rec-historical")
    request = AsyncMock(return_value={"items": [stale], "total": 1, "has_more": False})
    monkeypatch.setattr(FeishuClient, "request", request)

    response = await client.post(f"/api/v1/hr/employees/{current.id}/sync-to-feishu")
    assert response.status_code == 409
    request.assert_awaited_once()
    assert request.call_args.args[1].endswith("/records/search")

    response = await client.post("/api/v1/hr/employees/sync-from-feishu")
    assert response.status_code == 200
    assert response.json()["data"]["skipped"] == 1
    await db_session.refresh(current)
    assert current.feishu_record_id is None
    assert current.is_deleted is False


@pytest.mark.asyncio
async def test_cleanup_pins_the_original_hire_from_a_multi_record_lookup(
    db_session: AsyncSession,
    monkeypatch,
    employee_feishu_source,
) -> None:
    from app.modules.hr.employee_retirement import deliver_pending_employee_retirements

    employee_feishu_source.enable_push_to_feishu = True
    await db_session.flush()
    async with AsyncSession(
        bind=await db_session.connection(),
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    ) as db:
        old = _employee("CLEANUP-LOOKUP", None)
        old.is_deleted = True
        old.status = "离职"
        db.add(old)
        await db.flush()
        await EmployeeService(db).queue_feishu_retirement(old)
        successor = _employee("CLEANUP-LOOKUP", "rec-later-hire")
        successor.hire_date = date(2026, 6, 1)
        db.add(successor)
        await db.commit()
        old_id = old.id
        successor_id = successor.id

        earlier = _remote("CLEANUP-LOOKUP", "rec-earlier-hire")
        earlier["fields"]["姓名"] = old.name
        later = _remote("CLEANUP-LOOKUP", "rec-later-hire")
        later["fields"]["姓名"] = successor.name
        later["fields"]["进厂时间"] = 1_780_272_000_000
        request = AsyncMock(
            side_effect=[
                {"items": [later, earlier], "total": 2, "has_more": False},
                ReadTimeout("synthetic lost receipt"),
                {"record_id": "rec-earlier-hire", "deleted": True},
            ]
        )
        monkeypatch.setattr(FeishuClient, "request", request)

        await deliver_pending_employee_retirements(db)
        retired = await db.get(Employee, old_id)
        assert retired is not None and retired.feishu_retirement_pending
        assert retired.feishu_record_id == "rec-earlier-hire"
        assert retired.feishu_retired_record_key

        await deliver_pending_employee_retirements(db)
        await db.refresh(retired)
        current = await db.get(Employee, successor_id)
        assert not retired.feishu_retirement_pending
        assert current is not None and not current.is_deleted
        assert current.feishu_record_id == "rec-later-hire"
        [search, first_delete, second_delete] = request.await_args_list
        assert search.args[1].endswith("/records/search")
        assert first_delete.args == second_delete.args
        assert second_delete.args[1].endswith("/rec-earlier-hire")


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [None, "", "未登记", {"unexpected": True}])
async def test_employee_roster_does_not_infer_employment_status(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch,
    employee_feishu_source,
    status,
) -> None:
    employee = _employee("STATUS-EXISTING", "rec-existing")
    employee.status = "试用期"
    employee.offboarding_reason = "内部流程备注"
    db_session.add(employee)
    await db_session.flush()
    known = _remote("STATUS-EXISTING", "rec-existing")
    unknown = _remote("STATUS-NEW", "rec-new")
    for row in (known, unknown):
        del row["fields"]["在职状态"]
        if status is not None:
            row["fields"]["在职状态"] = status
        row["fields"]["离职原因"] = "名册中的离职字段"
    request = AsyncMock(
        return_value={
            "items": [known, unknown],
            "total": 2,
            "has_more": False,
        }
    )
    monkeypatch.setattr(FeishuClient, "request", request)

    response = await client.post("/api/v1/hr/employees/sync-from-feishu")

    assert response.status_code == 200
    await db_session.refresh(employee)
    assert employee.status == "试用期"
    assert employee.name == "飞书档案"
    assert employee.offboarding_reason == "内部流程备注"
    assert response.json()["data"]["skipped"] == 1
    lookup = select(Employee).where(Employee.employee_number == "STATUS-NEW")
    assert await db_session.scalar(lookup) is None

    known["fields"]["在职状态"] = "正式"
    unknown["fields"]["在职状态"] = "正式"
    refreshed = await client.post("/api/v1/hr/employees/sync-from-feishu")
    assert refreshed.status_code == 200
    imported = await db_session.scalar(lookup)
    assert imported is not None and imported.status == "正式"
    await db_session.refresh(employee)
    assert employee.status == "正式"


@pytest.mark.asyncio
async def test_employee_roster_with_only_unusable_rows_does_not_archive(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch,
    employee_feishu_source,
) -> None:
    employee = _employee("STATUS-ABSENT", "rec-absent")
    db_session.add(employee)
    await db_session.flush()
    inactive = _remote("STATUS-DEPARTED", "rec-departed")
    inactive["fields"]["在职状态"] = "离职"
    monkeypatch.setattr(
        FeishuClient,
        "request",
        AsyncMock(
            return_value={
                "items": [inactive],
                "total": 1,
                "has_more": False,
            }
        ),
    )

    response = await client.post("/api/v1/hr/employees/sync-from-feishu")

    assert response.status_code == 200
    assert response.json()["data"] == {
        "created": 0,
        "updated": 0,
        "deleted": 0,
        "failed": 0,
        "skipped": 1,
        "total": 1,
    }
    await db_session.refresh(employee)
    assert employee.is_deleted is False


@pytest.mark.asyncio
@pytest.mark.parametrize("include_pending", [True, False])
async def test_employee_roster_preserves_local_approval_and_departure(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch,
    employee_feishu_source,
    include_pending: bool,
) -> None:
    pending = _employee("LOCAL-PENDING", "rec-pending")
    pending.status = "待审批"
    departed = _employee("LOCAL-DEPARTED", "rec-departed")
    departed.status = "离职"
    active = _employee("LOCAL-ACTIVE", "rec-active")
    db_session.add_all([pending, departed, active])
    await db_session.flush()
    stale_departure = _remote("LOCAL-ACTIVE", "rec-stale-departure")
    stale_departure["fields"]["在职状态"] = "离职"
    rows = [stale_departure, _remote("ROSTER-CURRENT", "rec-current")]
    if include_pending:
        rows.append(_remote("LOCAL-PENDING", "rec-pending"))
    monkeypatch.setattr(
        FeishuClient,
        "request",
        AsyncMock(
            return_value={
                "items": rows,
                "total": len(rows),
                "has_more": False,
            }
        ),
    )

    response = await client.post("/api/v1/hr/employees/sync-from-feishu")

    assert response.status_code == 200
    assert response.json()["data"]["deleted"] == 0
    for employee, expected in (
        (pending, "待审批"),
        (departed, "离职"),
        (active, "在职"),
    ):
        await db_session.refresh(employee)
        assert employee.status == expected
        assert employee.name == "员工档案"
        assert employee.is_deleted is False
    assert active.feishu_record_id == "rec-active"


@pytest.mark.asyncio
@pytest.mark.parametrize("changed_column", ["app_token", "base_table_id"])
async def test_employee_source_switch_does_not_reuse_a_record_id(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch,
    employee_feishu_source,
    changed_column,
) -> None:
    employee_feishu_source.enable_push_to_feishu = True
    request = AsyncMock(
        return_value={
            "items": [_remote("SOURCE-A", "rec-shared")],
            "total": 1,
            "has_more": False,
        }
    )
    monkeypatch.setattr(FeishuClient, "request", request)
    monkeypatch.setattr("app.platform.audit.service.record_audit_log", AsyncMock())
    base = "/api/v1/hr/employees"
    assert (await client.post(f"{base}/sync-from-feishu")).status_code == 200
    old = await db_session.scalar(
        select(Employee).where(Employee.employee_number == "SOURCE-A")
    )
    assert old is not None and old.feishu_record_id == "rec-shared"
    setattr(employee_feishu_source, changed_column, "new-roster-source")
    await db_session.flush()

    request.reset_mock()
    request.return_value = {
        "record": {"record_id": "rec-shared"},
        "record_id": "rec-shared",
        "deleted": True,
    }
    push = await client.post(f"{base}/{old.id}/sync-to-feishu")
    removed = await client.delete(f"{base}/{old.id}")
    assert push.status_code == removed.status_code == 409
    assert push.json()["detail"]["error_code"] == "employee_feishu_source_unconfirmed"
    assert (
        removed.json()["detail"]["error_code"] == "employee_feishu_source_unconfirmed"
    )
    request.assert_not_awaited()

    request.return_value = {
        "items": [_remote("SOURCE-B", "rec-shared"), _remote("SOURCE-C", "rec-new")],
        "total": 2,
        "has_more": False,
    }
    pulled = await client.post(f"{base}/sync-from-feishu")
    assert pulled.status_code == 200
    await db_session.refresh(old)
    assert old.is_deleted is False
    assert old.feishu_record_id == "rec-shared"
    status = await client.get(f"{base}/sync-status")
    assert status.status_code == 200
    data = status.json()["data"]
    assert data["synced_count"] == 2
    assert data["unsynced_count"] == data["local_total"] - 2
    roster = await client.get(base, params={"keyword": "SOURCE-A"})
    assert roster.status_code == 200
    [employee] = roster.json()["data"]
    assert employee["feishu_record_id"] is None
    assert employee["feishu_synced_at"] is None

    request.return_value = {
        "items": [
            _remote("SOURCE-B", "rec-shared"),
            _remote("SOURCE-A", "rec-rebound"),
        ],
        "total": 2,
        "has_more": False,
    }
    assert (await client.post(f"{base}/sync-from-feishu")).status_code == 200
    await db_session.refresh(old)
    assert old.feishu_record_id == "rec-rebound"
    request.return_value = {"record": {"record_id": "rec-rebound"}}
    assert (await client.post(f"{base}/{old.id}/sync-to-feishu")).status_code == 200
    app_token, table_id = (
        employee_feishu_source.app_token,
        employee_feishu_source.base_table_id,
    )
    assert request.call_args.args[1] == (
        f"/bitable/v1/apps/{app_token}/tables/{table_id}/records/rec-rebound"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["push", "delete"])
@pytest.mark.parametrize("match", ["exact", "different", "unnumbered"])
async def test_legacy_link_requires_proof_before_remote_mutation(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch,
    employee_feishu_source,
    operation,
    match,
) -> None:
    employee_feishu_source.enable_push_to_feishu = True
    employee = _employee(
        "SOURCE-LEGACY" if match != "unnumbered" else None, "rec-legacy"
    )
    employee.feishu_source_key = None
    db_session.add(employee)
    await db_session.flush()
    remote_id = "rec-legacy" if match == "exact" else "rec-other"
    request = AsyncMock(
        side_effect=[
            {
                "items": [_remote("SOURCE-LEGACY", remote_id)],
                "total": 1,
                "has_more": False,
            },
            {
                "record": {"record_id": "rec-legacy"},
                "record_id": "rec-legacy",
                "deleted": True,
            },
        ]
    )
    monkeypatch.setattr(FeishuClient, "request", request)
    monkeypatch.setattr("app.platform.audit.service.record_audit_log", AsyncMock())

    url = f"/api/v1/hr/employees/{employee.id}"
    response = (
        await client.post(f"{url}/sync-to-feishu")
        if operation == "push"
        else await client.delete(url)
    )
    await db_session.refresh(employee)
    if match == "exact":
        assert response.status_code == 200
        assert request.await_count == 2
        assert request.await_args_list[0].args[1].endswith("/records/search")
        assert request.await_args_list[1].args[1].endswith("/rec-legacy")
        assert employee.is_deleted is (operation == "delete")
        if operation == "push":
            assert employee.feishu_source_key == feishu_table_key(
                "test-app", "test-roster"
            )
        else:
            assert employee.feishu_retired_record_key is not None
    else:
        assert response.status_code == 409
        assert (
            response.json()["detail"]["error_code"]
            == "employee_feishu_source_unconfirmed"
        )
        assert employee.is_deleted is False
        assert employee.feishu_source_key is None
        assert request.await_count == (1 if match == "different" else 0)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fault",
    [
        "cursor",
        "short",
        "repeated_id",
        "repeated_token",
        "missing_total",
        "timeout",
        "duplicate_employee",
    ],
)
async def test_invalid_employee_snapshot_preserves_the_local_roster(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch,
    employee_feishu_source,
    fault,
) -> None:
    employee = _employee("SNAPSHOT-2", "rec-person-2")
    db_session.add(employee)
    await db_session.flush()
    item = _remote("SNAPSHOT-1", "rec-person-1")
    first = {"total": 3, "has_more": True, "page_token": "p2", "items": [item]}
    pages = {
        "cursor": [{**first, "page_token": None}],
        "short": [{**first, "has_more": False}],
        "repeated_id": [first, {"total": 3, "has_more": False, "items": [item]}],
        "repeated_token": [
            first,
            {**first, "items": [_remote("SNAPSHOT-6", "rec-other")]},
        ],
        "missing_total": [{"has_more": False, "items": [item]}],
        "timeout": [first, ReadTimeout("synthetic private diagnostic")],
        "duplicate_employee": [
            {
                "has_more": False,
                "total": 2,
                "items": [item, _remote("SNAPSHOT-1", "rec-duplicate-number")],
            }
        ],
    }[fault]
    read = AsyncMock(side_effect=pages)
    monkeypatch.setattr(FeishuClient, "request", read)

    response = await client.post("/api/v1/hr/employees/sync-from-feishu")

    expected_status = 409 if fault == "duplicate_employee" else 502
    assert response.status_code == response.json()["code"] == expected_status
    assert (await db_session.get(Employee, employee.id)).is_deleted is False
    assert (
        await db_session.scalar(
            select(Employee.id).where(Employee.employee_number == "SNAPSHOT-1")
        )
        is None
    )
    assert read.await_count == len(pages)


@pytest.mark.asyncio
async def test_complete_employee_snapshot_preserves_blank_number_links_and_history(
    client: AsyncClient, db_session: AsyncSession, monkeypatch, employee_feishu_source
) -> None:
    blank_number = _employee("SNAPSHOT-3", "rec-blank-number")
    missing = _employee("SNAPSHOT-4", "rec-retired")
    db_session.add_all([blank_number, missing])
    await db_session.flush()
    history = OffboardingRecord(
        employee_id=missing.id,
        employee_number="SNAPSHOT-4",
        offboarding_date=date(2025, 1, 1),
    )
    db_session.add(history)
    await db_session.flush()
    monkeypatch.setattr(
        FeishuClient,
        "request",
        AsyncMock(
            side_effect=[
                {
                    "total": 2,
                    "has_more": True,
                    "page_token": "next",
                    "items": [_remote("SNAPSHOT-5", "rec-person-5")],
                },
                {
                    "total": 2,
                    "has_more": False,
                    "items": [_remote("", "rec-blank-number")],
                },
            ]
        ),
    )

    response = await client.post("/api/v1/hr/employees/sync-from-feishu")

    assert response.status_code == 200
    assert response.json()["data"]["total"] == 2
    assert response.json()["data"]["created"] == 1
    assert response.json()["data"]["skipped"] == 1
    await db_session.refresh(blank_number)
    await db_session.refresh(missing)
    await db_session.refresh(history)
    assert blank_number.is_deleted is False
    assert missing.is_deleted is True
    assert history.employee_id == missing.id


@pytest.mark.asyncio
async def test_employee_snapshot_requires_all_departments(
    client: AsyncClient, monkeypatch, employee_feishu_source
) -> None:
    monkeypatch.setattr(
        "app.modules.hr.api.employee_page_scope",
        AsyncMock(return_value=DepartmentScope(department_names={"测试部门"})),
    )
    read = AsyncMock(return_value={"items": [], "total": 0, "has_more": False})
    monkeypatch.setattr(FeishuClient, "request", read)

    response = await client.post("/api/v1/hr/employees/sync-from-feishu")

    assert response.status_code == response.json()["code"] == 403
    read.assert_not_awaited()


@pytest.mark.asyncio
async def test_employee_snapshot_respects_pull_configuration(
    client: AsyncClient, monkeypatch, employee_feishu_source
) -> None:
    employee_feishu_source.enable_pull_from_feishu = False
    read = AsyncMock()
    monkeypatch.setattr(FeishuClient, "request", read)
    response = await client.post("/api/v1/hr/employees/sync-from-feishu")
    assert response.status_code == response.json()["code"] == 400
    assert response.json()["message"] == "员工飞书多维表格未启用拉取"
    read.assert_not_awaited()


@pytest.mark.asyncio
async def test_employee_snapshot_partial_write_preserves_absent_local_rows(
    client: AsyncClient, db_session: AsyncSession, monkeypatch, employee_feishu_source
) -> None:
    current = _employee("SNAPSHOT-7", "rec-active")
    archived_hire = _employee("SNAPSHOT-7", "rec-old-hire")
    archived_hire.is_deleted = True
    absent = _employee("SNAPSHOT-8", "rec-absent")
    db_session.add_all([current, archived_hire, absent])
    await db_session.flush()
    malformed = _remote("SNAPSHOT-9", "rec-malformed")
    del malformed["fields"]["进厂时间"]
    items = [_remote("SNAPSHOT-7", "rec-active"), malformed]
    monkeypatch.setattr(
        FeishuClient,
        "request",
        AsyncMock(return_value={"items": items, "total": 2, "has_more": False}),
    )

    response = await client.post("/api/v1/hr/employees/sync-from-feishu")

    assert response.status_code == 200
    assert response.json()["data"] == dict(
        created=0, updated=1, deleted=0, failed=1, skipped=0, total=2
    )
    await db_session.refresh(current)
    await db_session.refresh(archived_hire)
    await db_session.refresh(absent)
    assert current.name == "飞书档案"
    assert archived_hire.is_deleted is True
    assert absent.is_deleted is False


@pytest.mark.asyncio
async def test_employee_create_reports_missing_feishu_receipt(
    client: AsyncClient, monkeypatch, employee_feishu_source
) -> None:
    async def empty_receipt(method, path, **_kwargs):
        if path.endswith("/records/search"):
            return {"items": [], "total": 0, "has_more": False}
        return {}

    request = AsyncMock(side_effect=empty_receipt)
    monkeypatch.setattr(FeishuClient, "request", request)
    monkeypatch.setattr("app.platform.audit.service.record_audit_log", AsyncMock())

    response = await client.post(
        "/api/v1/hr/employees",
        json={
            "employee_number": "PUSH-MISSING-RECEIPT",
            "name": "测试建档",
            "department": "测试部门",
            "position": "操作员",
            "hire_date": "2026-10-01",
        },
    )

    assert response.status_code == 201
    assert response.json()["data"]["feishu_record_id"] is None
    assert response.json()["meta"]["feishu_sync_status"].startswith("failed")
    assert (
        sum(call.args[1].endswith("/records") for call in request.await_args_list) == 1
    )


@pytest.mark.asyncio
async def test_manual_employee_push_rejects_ambiguous_feishu_target(
    client: AsyncClient, db_session: AsyncSession, monkeypatch, employee_feishu_source
) -> None:
    employee = _employee("PUSH-1", None)
    db_session.add(employee)
    await db_session.flush()
    candidates = [_remote("PUSH-1", "rec-first"), _remote("PUSH-1", "rec-second")]
    request = AsyncMock(
        side_effect=[
            {"items": candidates, "total": 2, "has_more": False},
            {"record": {"record_id": "rec-first"}},
        ]
    )
    monkeypatch.setattr(FeishuClient, "request", request)
    monkeypatch.setattr("app.platform.audit.service.record_audit_log", AsyncMock())

    response = await client.post(f"/api/v1/hr/employees/{employee.id}/sync-to-feishu")

    assert response.status_code == response.json()["code"] == 409
    assert employee.feishu_record_id is None
    request.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("remote_id", ["rec-other", None, "rec-target"])
async def test_employee_push_requires_the_linked_record_receipt(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch,
    employee_feishu_source,
    remote_id: str | None,
) -> None:
    employee = _employee("PUSH-2", "rec-target")
    sync_date = date(2020, 1, 1)
    employee.feishu_synced_at = sync_date
    db_session.add(employee)
    await db_session.flush()
    request = AsyncMock(return_value={"record": {"record_id": remote_id}})
    monkeypatch.setattr(FeishuClient, "request", request)
    monkeypatch.setattr("app.platform.audit.service.record_audit_log", AsyncMock())

    response = await client.post(f"/api/v1/hr/employees/{employee.id}/sync-to-feishu")

    status = 200 if remote_id == "rec-target" else 502
    assert response.status_code == response.json()["code"] == status
    assert employee.feishu_record_id == "rec-target"
    assert employee.feishu_synced_at == (date.today() if status == 200 else sync_date)
    request.assert_awaited_once()
    assert request.call_args.args[0] == "PUT"


@pytest.mark.asyncio
async def test_employee_push_reuses_token_after_unconfirmed_create(
    client: AsyncClient, db_session: AsyncSession, monkeypatch, employee_feishu_source
) -> None:
    employee = _employee("PUSH-3", None)
    db_session.add(employee)
    await db_session.flush()
    empty_search = {"items": [], "total": 0, "has_more": False}
    request = AsyncMock(
        side_effect=[
            empty_search,
            ReadTimeout("synthetic private diagnostic"),
            empty_search,
            {"record": {"record_id": "rec-confirmed"}},
        ]
    )
    monkeypatch.setattr(FeishuClient, "request", request)
    monkeypatch.setattr("app.platform.audit.service.record_audit_log", AsyncMock())

    url = f"/api/v1/hr/employees/{employee.id}/sync-to-feishu"
    failed = await client.post(url)
    assert failed.status_code == 502
    assert "synthetic private diagnostic" not in failed.text
    assert employee.feishu_record_id is None

    confirmed = await client.post(url)
    assert confirmed.status_code == 200
    assert confirmed.json()["data"]["feishu_record_id"] == "rec-confirmed"
    posts = [
        call for call in request.await_args_list if call.args[1].endswith("/records")
    ]
    assert len(posts) == 2
    first, second = [call.kwargs["params"]["client_token"] for call in posts]
    assert first == second
    assert UUID(first).version == 4


@pytest.mark.asyncio
async def test_employee_push_respects_disabled_direction(
    client: AsyncClient, db_session: AsyncSession, monkeypatch, employee_feishu_source
) -> None:
    employee_feishu_source.enable_push_to_feishu = False
    employee = _employee("PUSH-4", "rec-bound")
    db_session.add(employee)
    await db_session.flush()
    request = AsyncMock()
    monkeypatch.setattr(FeishuClient, "request", request)
    response = await client.post(f"/api/v1/hr/employees/{employee.id}/sync-to-feishu")

    assert response.status_code == response.json()["code"] == 400
    assert employee.feishu_synced_at is None
    request.assert_not_awaited()


@pytest.mark.asyncio
async def test_public_employee_without_number_can_retry_on_same_identity(
    client: AsyncClient, db_session: AsyncSession, monkeypatch, employee_feishu_source
) -> None:
    request = AsyncMock(side_effect=[{}, {"record": {"record_id": "rec-public"}}])
    monkeypatch.setattr(FeishuClient, "request", request)
    monkeypatch.setattr("app.platform.audit.service.record_audit_log", AsyncMock())

    created = await client.post(
        "/api/v1/hr/employees/public-create",
        json={
            "name": "扫码试验员工",
            "department": "测试部门",
            "position": "操作员",
            "hire_date": "2026-10-01",
        },
    )

    assert created.status_code == 201
    payload = created.json()
    assert payload["data"]["employee_number"] is None
    assert payload["data"]["feishu_record_id"] is None
    assert payload["meta"]["feishu_sync_status"].startswith("failed")
    employee_id = UUID(payload["data"]["id"])
    confirmed = await client.post(f"/api/v1/hr/employees/{employee_id}/sync-to-feishu")
    assert confirmed.status_code == 200
    employee = await db_session.get(Employee, employee_id)
    assert employee is not None and employee.feishu_record_id == "rec-public"
    [first, second] = request.await_args_list
    assert all(call.args[1].endswith("/records") for call in (first, second))
    assert (
        first.kwargs["params"]["client_token"]
        == second.kwargs["params"]["client_token"]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "receipt",
    [
        None,
        {},
        {"record_id": "rec-delete", "deleted": False},
        {"record_id": "other", "deleted": True},
    ],
)
async def test_employee_delete_unconfirmed_keeps_local_employee(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch,
    employee_feishu_source,
    receipt,
) -> None:
    employee_feishu_source.enable_push_to_feishu = True
    employee = _employee("DELETE-1", "rec-delete")
    db_session.add(employee)
    await db_session.flush()
    request = (
        AsyncMock(side_effect=ReadTimeout("synthetic private diagnostic"))
        if receipt is None
        else AsyncMock(return_value=receipt)
    )
    monkeypatch.setattr(FeishuClient, "request", request)
    monkeypatch.setattr("app.platform.audit.service.record_audit_log", AsyncMock())

    response = await client.delete(f"/api/v1/hr/employees/{employee.id}")

    assert response.status_code == response.json()["code"] == 502
    assert response.json()["detail"]["error_code"] == "employee_delete_unconfirmed"
    assert "synthetic private diagnostic" not in response.text
    await db_session.refresh(employee)
    assert employee.is_deleted is False
    assert employee.feishu_retired_record_key is None
    request.assert_awaited_once()


@pytest.mark.asyncio
async def test_employee_delete_preserves_linked_employee_when_push_disabled(
    client: AsyncClient, db_session: AsyncSession, monkeypatch, employee_feishu_source
) -> None:
    employee_feishu_source.enable_push_to_feishu = False
    employee = _employee("DELETE-RO", "rec-read-only")
    db_session.add(employee)
    await db_session.flush()
    request = AsyncMock()
    monkeypatch.setattr(FeishuClient, "request", request)

    response = await client.delete(f"/api/v1/hr/employees/{employee.id}")

    assert response.status_code == 409
    assert response.json()["detail"]["error_code"] == "employee_delete_blocked"
    await db_session.refresh(employee)
    assert employee.is_deleted is False
    request.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mode",
    [
        "explicit",
        "already_missing",
        "offboarding_queued",
        "offboarding_source_switch",
        "legacy_marker",
    ],
)
async def test_retired_feishu_record_cannot_overwrite_or_archive_a_rehire(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch,
    employee_feishu_source,
    mode,
) -> None:
    employee_feishu_source.enable_push_to_feishu = True
    old = _employee("DELETE-2", "rec-old-hire")
    db_session.add(old)
    await db_session.flush()
    request = AsyncMock(return_value={"record_id": "rec-old-hire", "deleted": True})
    monkeypatch.setattr(FeishuClient, "request", request)
    monkeypatch.setattr("app.platform.audit.service.record_audit_log", AsyncMock())

    if mode in {"offboarding_queued", "offboarding_source_switch", "legacy_marker"}:
        old.status = "离职"
        old.is_deleted = True
        await db_session.flush()
        if mode == "legacy_marker":
            old.feishu_retired_record_key = feishu_record_key(
                "test-app", "test-roster", "rec-old-hire"
            )
            await db_session.flush()
        elif mode == "offboarding_source_switch":
            employee_feishu_source.base_table_id = "new-roster"
            await db_session.flush()
            await EmployeeService(db_session).queue_feishu_retirement(old)
            employee_feishu_source.base_table_id = "test-roster"
            await db_session.flush()
        else:
            await EmployeeService(db_session).queue_feishu_retirement(old)
        assert old.status == "离职"
    else:
        if mode == "already_missing":
            request.side_effect = FeishuApiError(
                1254043, "synthetic private diagnostic"
            )
        response = await client.delete(f"/api/v1/hr/employees/{old.id}")
        assert response.status_code == response.json()["code"] == 200
    assert old.is_deleted is True
    assert old.feishu_retired_record_key
    if mode in {"legacy_marker", "offboarding_source_switch", "offboarding_queued"}:
        request.assert_not_awaited()
    else:
        request.assert_awaited_once()
        assert request.call_args.args[0] == "DELETE"
        assert request.call_args.args[1].endswith("/rec-old-hire")

    current = _employee("DELETE-2", "rec-current-hire")
    db_session.add(current)
    await db_session.flush()
    request.reset_mock()
    await EmployeeService(db_session).queue_feishu_retirement(old)
    request.assert_not_awaited()

    stale = _remote("DELETE-2", "rec-old-hire")
    stale_without_number = _remote("", "rec-old-hire")
    other = _remote("DELETE-3", "rec-other")
    matched = _remote("DELETE-2", "rec-current-hire")
    request.side_effect = [
        {"items": [stale_without_number, other], "has_more": False, "total": 2},
        {"items": [stale, matched, other], "has_more": False, "total": 3},
    ]

    missing_rehire = await client.post("/api/v1/hr/employees/sync-from-feishu")
    assert missing_rehire.status_code == 200
    assert missing_rehire.json()["data"]["skipped"] == 1
    await db_session.refresh(current)
    assert current.is_deleted is False
    assert current.feishu_record_id == "rec-current-hire"
    assert current.name == "员工档案"

    both = await client.post("/api/v1/hr/employees/sync-from-feishu")
    assert both.status_code == 200
    assert both.json()["data"]["failed"] == 0
    assert both.json()["data"]["skipped"] >= 1
    await db_session.refresh(current)
    assert current.feishu_record_id == "rec-current-hire"
    assert current.name == "飞书档案"
