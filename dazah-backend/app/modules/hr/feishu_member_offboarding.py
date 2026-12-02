"""Persist and apply employee departures observed in the HR contact snapshot."""

import logging
from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.modules.hr.models import Employee, HrFeishuOffboardingEvent, OffboardingOrigin
from app.modules.hr.repository import EmployeeRepository

logger = logging.getLogger(__name__)


async def stage_offboarding_events(
    db: AsyncSession,
    transitions: dict[str, dict[str, Any]],
    contacts: list[dict[str, Any]],
) -> None:
    """Save departures and cancel reactivated accounts in the snapshot transaction."""
    identities: dict[str, set[tuple[str | None, str]]] = {}
    for contact in contacts:
        identities.setdefault(contact["open_id"], set()).add(
            (contact["employee_no"], contact["status"])
        )
    active_accounts = {
        open_id
        for open_id, versions in identities.items()
        if any(status == "1" for _, status in versions)
    }
    if active_accounts:
        await db.execute(
            update(HrFeishuOffboardingEvent)
            .where(
                HrFeishuOffboardingEvent.state == "pending",
                HrFeishuOffboardingEvent.contact_open_id.in_(active_accounts),
            )
            .values(state="cancelled")
        )
    prefix = get_settings().HR_FEISHU_MEMBER_EMPLOYEE_NO_PREFIX
    candidates = [
        item
        for open_id, item in transitions.items()
        if len(identities[open_id]) == 1
        and item["employee_no"]
        and item["employee_no"].startswith(prefix or "")
    ]
    if not candidates:
        return
    employees = await db.execute(
        select(Employee.employee_number, Employee.id).where(
            Employee.is_deleted.is_(False),
            Employee.employee_number.in_({item["employee_no"] for item in candidates}),
        )
    )
    ids_by_number = {number: employee_id for number, employee_id in employees}
    for item in candidates:
        employee_id = ids_by_number.get(item["employee_no"])
        if employee_id is not None:
            db.add(
                HrFeishuOffboardingEvent(
                    contact_open_id=item["open_id"],
                    employee_id=employee_id,
                    employee_number=item["employee_no"],
                    account_status=item["status"],
                    occurred_at=item["status_changed_at"],
                )
            )


async def process_pending_offboarding_events(db: AsyncSession) -> None:
    """Try each outstanding event once, isolating transactions across employees."""
    pending = select(HrFeishuOffboardingEvent).where(
        HrFeishuOffboardingEvent.state == "pending",
        HrFeishuOffboardingEvent.is_deleted.is_(False),
    )
    ids = await db.execute(
        pending.with_only_columns(HrFeishuOffboardingEvent.id).order_by(
            HrFeishuOffboardingEvent.occurred_at, HrFeishuOffboardingEvent.id
        )
    )
    for event_id in ids.scalars().all():
        try:
            result = await db.execute(
                pending.where(HrFeishuOffboardingEvent.id == event_id)
                .with_for_update(skip_locked=True)
                .execution_options(populate_existing=True)
            )
            event = result.scalar_one_or_none()
            if event is not None:
                completed = await auto_offboard(
                    db,
                    employee_id=event.employee_id,
                    employee_number=event.employee_number,
                    account_status=event.account_status,
                    change_at=event.occurred_at,
                )
                event.state = "completed" if completed else "cancelled"
            await db.commit()
        except Exception as exc:
            await db.rollback()
            logger.warning(
                "HR automatic departure pending retry: event_id=%s error=%s",
                event_id,
                type(exc).__name__,
            )


async def auto_offboard(
    db: AsyncSession,
    *,
    employee_id: UUID,
    employee_number: str,
    account_status: str,
    change_at: datetime | None,
) -> bool:
    """检测到「在职→冻结/离职」时自动把员工从员工档案转入离职台账。

    更新离职状态和最后工作日，复用或创建离职台账，再软删员工档案并尝试清理飞书。
    """
    from app.modules.hr.schemas import OffboardingRecordCreate
    from app.modules.hr.service import (
        EmployeeService,
        OffboardingRecordService,
        assert_offboarding_not_pending_delete,
    )

    prefix = get_settings().HR_FEISHU_MEMBER_EMPLOYEE_NO_PREFIX
    if account_status not in {"2", "4"} or not employee_number.startswith(prefix or ""):
        return False

    emp_repo = EmployeeRepository(db)
    employee = await emp_repo.get_by_id(employee_id, for_update=True)
    if employee is None or employee.employee_number != employee_number:
        return False

    change_d = change_at.date() if change_at else date.today()

    # 1. 更新员工档案：在职→离职 + 最后工作日
    employee.status = "离职"
    employee.last_working_day = change_d
    await emp_repo.update(employee)

    # 2. 创建离职台账记录（内部同步飞书离职管理表 + 设状态离职）
    # 同工号同名已有未删除离职记录（如 HR 已手动录入）时跳过自动建档，
    # 避免产生重复；员工档案联动（转离职/删飞书档案/软删）照常执行
    svc = OffboardingRecordService(db)
    existing_record = await svc.repo.get_existing_employee_departure(employee)
    if existing_record:
        assert_offboarding_not_pending_delete(existing_record)
        existing_record.employee_id = employee.id
        existing_record.status = "离职"
        await svc.repo.update(existing_record)
        await emp_repo.soft_delete(employee)
        await EmployeeService(db).queue_feishu_retirement(employee)
    else:
        # 仅「暂停使用/冻结」（status=4）标记为账号冻结；
        # 正常离职（status=2）用正常离职原因
        is_frozen = account_status == "4"
        data = OffboardingRecordCreate(
            employee_id=employee.id,
            employee_number=employee_number,
            name=employee.name,
            domain_account=employee.domain_account,
            gender=employee.gender,
            department=employee.department,
            sub_department=employee.sub_department,
            position=employee.position,
            level=employee.level,
            employment_type=employee.employment_type,
            hire_date=employee.hire_date,
            phone=employee.phone,
            email=employee.email,
            offboarding_date=change_d,
            offboarding_type="其他" if is_frozen else "正常离职",
            reason=(
                "飞书账号冻结/暂停使用，自动转离职"
                if is_frozen
                else "飞书账号状态变更离职，自动转离职"
            ),
            status="离职",
        )
        await svc.create_record(data, origin=OffboardingOrigin.CONTACT_EVENT)

    return True
