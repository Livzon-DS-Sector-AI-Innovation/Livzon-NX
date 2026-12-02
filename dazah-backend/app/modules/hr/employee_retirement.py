"""Remove the verified Feishu archive of an employee retired in Dazah."""

import logging
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.hr.feishu.bitable import feishu_scoped_record_key, feishu_table_key
from app.modules.hr.feishu.employee_datasource import EmployeeRecord
from app.modules.hr.models import Employee
from app.modules.hr.repository import EmployeeRepository
from app.modules.hr.service import EmployeeBitableUnavailable, EmployeeService

logger = logging.getLogger(__name__)


def _stop_retirement(employee: Employee, reason: str) -> None:
    employee.feishu_retirement_pending = False
    logger.warning(
        "HR employee archive cleanup needs review: id=%s reason=%s",
        employee.id,
        reason,
    )


def _matches_hire(employee: Employee, record: EmployeeRecord) -> bool:
    return (
        employee.name.strip() == record.name.strip()
        and employee.hire_date == record.hire_date
    )


async def _cleanup_retired_employee(db: AsyncSession, employee_id: UUID) -> None:
    service = EmployeeService(db)
    repo = service.repo
    await repo.lock_feishu_snapshot()
    employee = await repo.get_by_id_include_deleted(employee_id, for_update=True)
    if (
        employee is None
        or not employee.is_deleted
        or not employee.feishu_retirement_pending
    ):
        return
    try:
        bitable = await service._get_bitable(for_push=True)
    except EmployeeBitableUnavailable:
        return
    source_key = feishu_table_key(bitable.client.app_token, bitable.table_id)
    if source_key != employee.feishu_retirement_source_key:
        return

    record_id = employee.feishu_record_id
    confirmed = bool(record_id) and employee.feishu_source_key == source_key
    if not confirmed:
        employee_number = employee.employee_number
        if not employee_number:
            _stop_retirement(employee, "original_record_unconfirmed")
            return
        candidates = await bitable.find_records_by_employee_number(employee_number)
        if not candidates:
            employee.feishu_retirement_pending = False
            return
        successor = await repo.get_by_employee_number(employee_number)
        candidates_for_old = [
            record
            for record in candidates
            if (not record_id or record_id == record.record_id)
            and _matches_hire(employee, record)
        ]
        if (
            not candidates_for_old
            and successor
            and all(_matches_hire(successor, record) for record in candidates)
        ):
            _stop_retirement(employee, "current_employee_record")
            return
        if len(candidates_for_old) != 1 or (
            successor and _matches_hire(successor, candidates_for_old[0])
        ):
            logger.warning(
                "HR employee archive identity unconfirmed: id=%s", employee_id
            )
            return
        record_id = candidates_for_old[0].record_id

    assert record_id is not None
    key = feishu_scoped_record_key(source_key, record_id)
    await repo.lock_feishu_record(key)
    if await repo.feishu_record_has_other_owner(employee_id, source_key, record_id):
        if employee.feishu_retired_record_key == key:
            employee.feishu_retired_record_key = None
        _stop_retirement(employee, "active_record_owner")
        return
    if not confirmed:
        employee.feishu_record_id = record_id
        employee.feishu_source_key = source_key
        employee.feishu_retired_record_key = key
        await db.commit()
        # A lost delete receipt must leave the original target available for replay.
        await _cleanup_retired_employee(db, employee_id)
        return

    await bitable.delete(record_id)
    employee.feishu_retirement_pending = False


async def deliver_pending_employee_retirements(db: AsyncSession) -> None:
    for employee_id in await EmployeeRepository(db).pending_feishu_retirement_ids():
        try:
            await _cleanup_retired_employee(db, employee_id)
            await db.commit()
        except Exception as exc:
            await db.rollback()
            logger.warning(
                "HR employee archive cleanup pending: id=%s error=%s",
                employee_id,
                type(exc).__name__,
            )
