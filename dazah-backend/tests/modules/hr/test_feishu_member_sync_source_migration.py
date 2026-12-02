"""飞书联系人同步测试：翻页失败抛异常、全量部门 BFS、失败保留旧数据"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.hr.feishu.contact import FeishuContact, FeishuContactError


@pytest.mark.asyncio
async def test_get_department_users_raises_when_page_fails():
    """翻页中途失败必须抛异常，而不是静默返回半截用户列表"""
    contact = FeishuContact()
    page1 = {
        "code": 0,
        "data": {
            "items": [{"open_id": "ou_1", "name": "张三"}],
            "has_more": True,
            "page_token": "t2",
        },
    }
    page2 = {"code": 99991663, "msg": "rate limit"}

    with patch.object(
        contact, "_make_request", new_callable=AsyncMock, side_effect=[page1, page2]
    ):
        with pytest.raises(FeishuContactError):
            await contact.get_department_users("od_x")


@pytest.mark.asyncio
async def test_get_department_children_raises_when_page_fails():
    """子部门翻页失败必须抛异常，避免 BFS 静默漏掉部门"""
    contact = FeishuContact()
    error_resp = {"code": 99991663, "msg": "rate limit"}

    with patch.object(
        contact, "_make_request", new_callable=AsyncMock, return_value=error_resp
    ):
        with pytest.raises(FeishuContactError):
            await contact.get_department_children("od_x")


@pytest.mark.asyncio
async def test_get_all_departments_bfs():
    """BFS 从根部门 0 遍历全部部门"""
    contact = FeishuContact()

    async def fake_children(dept_id: str):
        return {
            "0": [
                {"open_department_id": "od_a", "name": "部门A"},
                {"open_department_id": "od_b", "name": "部门B"},
            ],
            "od_a": [{"open_department_id": "od_a1", "name": "部门A1"}],
            "od_b": [],
            "od_a1": [],
        }[dept_id]

    with patch.object(contact, "get_department_children", side_effect=fake_children):
        depts = await contact.get_all_departments()

    assert [d["open_department_id"] for d in depts] == ["0", "od_a", "od_b", "od_a1"]
    assert depts[0]["name"] == "根部门"


def _mock_db() -> MagicMock:
    """构造带完整 execute 返回链的 db mock。

    AsyncMock 被 await 后返回 AsyncMock 实例本身，其属性（scalars/scalar_one_or_none）
    也是 AsyncMock，调用返回 coroutine 会导致 AttributeError。因此需为
    execute 的返回值显式设置普通 MagicMock 链：scalars().all() / scalar_one_or_none()。
    """
    db = MagicMock()
    db.execute = AsyncMock()

    # select(HrFeishuMember) 等查询结果的 scalars().all() 返回空列表
    scalars_mock = MagicMock()
    scalars_mock.all.return_value = []
    result_mock = MagicMock()
    result_mock.scalars.return_value = scalars_mock
    result_mock.scalar_one_or_none.return_value = None
    db.execute.return_value = result_mock

    db.add = MagicMock()
    db.commit = AsyncMock()
    db.flush = AsyncMock()
    return db


def _fake_user(open_id: str, name: str) -> dict:
    return {
        "open_id": open_id,
        "name": name,
        "mobile": "13800000000",
        "employee_no": "10001",
        "job_title": "操作工",
        "gender": 1,
        "avatar": {"avatar_240": "https://example.com/a.png"},
        "status": {"is_activated": True, "is_frozen": False, "is_resigned": False},
    }


@pytest.mark.asyncio
async def test_sync_keeps_existing_data_when_dept_fails(
    monkeypatch: pytest.MonkeyPatch,
):
    """某部门拉取失败时不重写全表，抛异常让任务标记失败"""
    from app.modules.hr import contract_settings_api as api

    # 成员同步改由人事专属应用拉取：隔离 DB 凭证解析
    monkeypatch.setattr(
        "app.modules.hr.feishu_settings_service.get_hr_feishu_app_credentials",
        AsyncMock(return_value=("cli_hr_test", "hr_secret_plain")),
    )

    db = _mock_db()

    departments = [
        {"open_department_id": "0", "name": "根部门"},
        {"open_department_id": "od_bad", "name": "失败部门"},
    ]

    async def fake_fetch(contact, dept_id):
        if dept_id == "od_bad":
            raise FeishuContactError("boom")
        return [_fake_user("ou_1", "张三")]

    with (
        patch.object(
            api.FeishuContact,
            "get_all_departments",
            new_callable=AsyncMock,
            return_value=departments,
        ),
        patch.object(api, "_fetch_dept_users_with_retry", side_effect=fake_fetch),
    ):
        with pytest.raises(Exception, match="失败部门"):
            await api._sync_feishu_members(db)

    db.commit.assert_not_called()


@pytest.mark.asyncio
async def test_sync_rewrites_when_all_depts_succeed(monkeypatch: pytest.MonkeyPatch):
    """全部部门成功时清空旧数据并写入新数据"""
    from app.modules.hr import contract_settings_api as api

    # 成员同步改由人事专属应用拉取：隔离 DB 凭证解析
    monkeypatch.setattr(
        "app.modules.hr.feishu_settings_service.get_hr_feishu_app_credentials",
        AsyncMock(return_value=("cli_hr_test", "hr_secret_plain")),
    )

    db = _mock_db()

    departments = [
        {"open_department_id": "0", "name": "根部门"},
        {"open_department_id": "od_a", "name": "部门A"},
    ]

    async def fake_fetch(contact, dept_id):
        if dept_id == "0":
            return [_fake_user("ou_root", "根用户")]
        return [_fake_user("ou_a", "部门A用户"), _fake_user("ou_a", "部门A用户")]

    with (
        patch.object(
            api.FeishuContact,
            "get_all_departments",
            new_callable=AsyncMock,
            return_value=departments,
        ),
        patch.object(api, "_fetch_dept_users_with_retry", side_effect=fake_fetch),
    ):
        await api._sync_feishu_members(db)

    db.execute.assert_called()  # select(HrFeishuMember) + delete(HrFeishuMember)
    assert db.add.call_count == 2  # open_id+部门 去重后 2 条
    db.commit.assert_awaited()


@pytest.mark.asyncio
async def test_sync_backfills_department_headcount_excluding_public_accounts(
    monkeypatch: pytest.MonkeyPatch,
):
    """同步成功后按联系人回填部门在职人数（排除无工号公用账号）。

    人事应用通讯录权限下飞书部门接口 member_count 恒为 0，
    部门在职人数必须以本地联系人真实人员统计为准。
    """
    from app.modules.hr import contract_settings_api as api

    monkeypatch.setattr(
        "app.modules.hr.feishu_settings_service.get_hr_feishu_app_credentials",
        AsyncMock(return_value=("cli_hr_test", "hr_secret_plain")),
    )

    db = _mock_db()
    departments = [{"open_department_id": "od_a", "name": "201一车间"}]

    async def fake_fetch(contact, dept_id):
        return [
            _fake_user("ou_real", "真实员工"),
            _fake_user("ou_pub", "201一车间公用账号"),
        ]

    with (
        patch.object(
            api.FeishuContact,
            "get_all_departments",
            new_callable=AsyncMock,
            return_value=departments,
        ),
        patch.object(api, "_fetch_dept_users_with_retry", side_effect=fake_fetch),
    ):
        await api._sync_feishu_members(db)

    backfill_sqls = [
        str(call.args[0])
        for call in db.execute.await_args_list
        if call.args and "UPDATE hr.departments" in str(call.args[0])
    ]
    assert backfill_sqls, "联系人同步成功后必须回填部门在职人数"
    assert "employee_no IS NOT NULL" in backfill_sqls[0]
    assert "m.status = '1'" in backfill_sqls[0]


@pytest.fixture
async def contact_sync_db(db_session: AsyncSession):
    async with AsyncSession(
        bind=await db_session.connection(),
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    ) as db:
        yield db


@pytest.mark.asyncio
@pytest.mark.parametrize("reactivated", [False, True])
async def test_member_departure_retries_after_contact_snapshot_advances(
    contact_sync_db: AsyncSession, monkeypatch: pytest.MonkeyPatch, reactivated: bool
) -> None:
    from datetime import date

    from sqlalchemy import select

    from app.modules.hr import contract_settings_api as api
    from app.modules.hr import feishu_member_offboarding
    from app.modules.hr.models import Employee, HrFeishuMember, HrFeishuOffboardingEvent

    db = contact_sync_db
    employee = Employee(
        employee_number="T-AUTO-OFFBOARD",
        name="测试员工",
        department="测试部门",
        position="操作员",
        hire_date=date(2025, 1, 1),
        status="在职",
    )
    member = HrFeishuMember(
        open_id="ou_retry_offboard",
        employee_no=employee.employee_number,
        name=employee.name,
        department=employee.department,
        status="1",
    )
    db.add_all([employee, member])
    await db.commit()
    employee_id = employee.id
    open_id = member.open_id
    monkeypatch.setattr(
        "app.modules.hr.feishu_settings_service.get_hr_feishu_app_credentials",
        AsyncMock(return_value=("test-contact", "test-secret")),
    )
    monkeypatch.setattr(
        api, "_resolve_ningxia_root_dept_id", AsyncMock(return_value="0")
    )
    monkeypatch.setattr(api, "_resolve_extra_root_dept_ids", AsyncMock(return_value=[]))
    monkeypatch.setattr(api.get_settings(), "HR_FEISHU_MEMBER_EMPLOYEE_NO_PREFIX", "")
    monkeypatch.setattr(
        api.FeishuContact,
        "get_all_departments",
        AsyncMock(
            return_value=[
                {"open_department_id": "0", "name": employee.department},
                {"open_department_id": "other", "name": "第二部门"},
            ]
        ),
    )
    frozen = _fake_user(member.open_id, employee.name)
    frozen["employee_no"] = employee.employee_number
    frozen["status"]["is_frozen"] = True
    monkeypatch.setattr(
        api, "_fetch_dept_users_with_retry", AsyncMock(return_value=[frozen])
    )
    # Simulate a first attempt that partially changes local state before failing.
    attempts = []

    async def offboard(
        session, *, employee_id, employee_number, account_status, change_at
    ):
        assert employee_number == "T-AUTO-OFFBOARD"
        assert account_status == "4"
        attempts.append(change_at)
        current = await session.get(Employee, employee_id)
        assert current is not None
        current.status = "离职"
        await session.flush()
        if len(attempts) == 1:
            raise RuntimeError("synthetic failure after changing employee")
        current.is_deleted = True
        return True

    monkeypatch.setattr(feishu_member_offboarding, "auto_offboard", offboard)

    await api._sync_feishu_members(db)
    rows = (
        await db.scalars(
            select(HrFeishuMember.status).where(HrFeishuMember.open_id == open_id)
        )
    ).all()
    assert rows == ["4", "4"]
    assert len(attempts) == 1
    await db.refresh(employee)
    assert employee.status == "在职"
    event = await db.scalar(
        select(HrFeishuOffboardingEvent).where(
            HrFeishuOffboardingEvent.contact_open_id == open_id
        )
    )
    assert event is not None and event.state == "pending"
    assert event.employee_id == employee_id

    if reactivated:
        frozen["status"]["is_frozen"] = False
    await api._sync_feishu_members(db)
    await db.refresh(employee)
    await db.refresh(event)
    assert event.state == ("cancelled" if reactivated else "completed")
    assert employee.is_deleted is not reactivated
    assert len(attempts) == (1 if reactivated else 2)
    assert set(attempts) == {event.occurred_at}

    await api._sync_feishu_members(db)
    assert len(attempts) == (1 if reactivated else 2)


@pytest.mark.asyncio
async def test_departure_retry_isolates_employees_and_keeps_rehire(
    contact_sync_db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, date, datetime, timedelta

    from sqlalchemy import select

    from app.modules.hr import feishu_member_offboarding as departures
    from app.modules.hr.models import Employee, HrFeishuOffboardingEvent

    def employee(number: str) -> Employee:
        return Employee(
            employee_number=number,
            name="测试员工",
            department="生产部",
            position="操作员",
            hire_date=date(2025, 1, 1),
            status="在职",
        )

    db = contact_sync_db
    old = employee("T-FAILED-DEPARTURE")
    other = employee("T-SECOND-DEPARTURE")
    db.add_all([old, other])
    await db.flush()
    old_id, other_id = old.id, other.id
    now = datetime.now(UTC)
    db.add_all(
        [
            HrFeishuOffboardingEvent(
                contact_open_id="ou_failure",
                employee_id=old.id,
                employee_number=old.employee_number,
                account_status="4",
                occurred_at=now - timedelta(seconds=1),
            ),
            HrFeishuOffboardingEvent(
                contact_open_id="ou_success",
                employee_id=other.id,
                employee_number=other.employee_number,
                account_status="4",
                occurred_at=now,
            ),
        ]
    )
    await db.commit()

    async def offboard(session, *, employee_id, **kwargs):
        row = await session.get(Employee, employee_id)
        row.status = "离职"
        row.is_deleted = True
        await session.flush()
        if employee_id == old_id:
            raise RuntimeError("synthetic first departure failure")
        return True

    with monkeypatch.context() as mocks:
        mocks.setattr(departures, "auto_offboard", offboard)
        await departures.process_pending_offboarding_events(db)
    await db.refresh(old)
    await db.refresh(other)
    assert old.status == "在职" and not old.is_deleted
    assert other.status == "离职" and other.is_deleted
    statement = select(HrFeishuOffboardingEvent).where(
        HrFeishuOffboardingEvent.employee_id.in_([old_id, other_id])
    )
    rows = {row.employee_id: row for row in (await db.scalars(statement)).all()}
    assert rows[old_id].state == "pending"
    assert rows[other_id].state == "completed"

    old.is_deleted = True
    await db.flush()
    successor = employee(old.employee_number)
    db.add(successor)
    await db.commit()
    monkeypatch.setattr(
        departures.get_settings(), "HR_FEISHU_MEMBER_EMPLOYEE_NO_PREFIX", ""
    )

    await departures.process_pending_offboarding_events(db)
    await db.refresh(successor)
    await db.refresh(rows[old_id])
    assert successor.status == "在职" and not successor.is_deleted
    assert rows[old_id].state == "cancelled"


@pytest.mark.asyncio
async def test_two_sync_workers_do_not_apply_the_same_departure(
    mirror_session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    from datetime import UTC, date, datetime
    from uuid import uuid4

    from sqlalchemy import delete

    from app.modules.hr import feishu_member_offboarding as departures
    from app.modules.hr.models import Employee, HrFeishuOffboardingEvent

    employee_id, event_id = uuid4(), uuid4()
    number = f"T-{employee_id.hex[:12]}"
    async with mirror_session_factory() as seed:
        seed.add(
            Employee(
                id=employee_id,
                employee_number=number,
                name="并发员工",
                department="生产部",
                position="操作员",
                hire_date=date(2025, 1, 1),
                status="在职",
            )
        )
        await seed.flush()
        seed.add(
            HrFeishuOffboardingEvent(
                id=event_id,
                contact_open_id=f"ou_{event_id.hex}",
                employee_id=employee_id,
                employee_number=number,
                account_status="4",
                occurred_at=datetime.now(UTC),
            )
        )
        await seed.commit()

    started = asyncio.Event()
    release = asyncio.Event()

    async def offboard(session, **identity):
        assert identity["employee_id"] == employee_id
        started.set()
        await release.wait()
        employee = await session.get(Employee, employee_id)
        employee.status = "离职"
        employee.is_deleted = True
        return True

    apply = AsyncMock(side_effect=offboard)
    monkeypatch.setattr(departures, "auto_offboard", apply)
    try:
        async with (
            mirror_session_factory() as first,
            mirror_session_factory() as second,
        ):
            task = asyncio.create_task(
                departures.process_pending_offboarding_events(first)
            )
            try:
                await asyncio.wait_for(started.wait(), timeout=5)
                await asyncio.wait_for(
                    departures.process_pending_offboarding_events(second), timeout=5
                )
                apply.assert_awaited_once()
                release.set()
                await asyncio.wait_for(task, timeout=5)
                event = await second.get(HrFeishuOffboardingEvent, event_id)
                assert event is not None and event.state == "completed"
                employee = await second.get(Employee, employee_id)
                assert employee is not None and employee.is_deleted
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
    finally:
        async with mirror_session_factory() as cleanup:
            await cleanup.execute(
                delete(HrFeishuOffboardingEvent).where(
                    HrFeishuOffboardingEvent.id == event_id
                )
            )
            await cleanup.execute(delete(Employee).where(Employee.id == employee_id))
            await cleanup.commit()
