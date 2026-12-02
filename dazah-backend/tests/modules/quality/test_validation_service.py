from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundException
from app.modules.quality.models.validation_execution_record import (
    ProcessValidationRecord,
)
from app.modules.quality.models.validation_record import ValidationRecord
from app.modules.quality.repository.validation import get_validation_by_id
from app.modules.quality.repository.validation_execution import (
    get_execution_record_by_master_id,
)
from app.modules.quality.schemas.validation import (
    CreateValidationRequest,
    UpdateValidationExecutionRequest,
    UpdateValidationRequest,
)
from app.modules.quality.service.validation import (
    create_validation,
    delete_validation,
    get_validation_detail,
    get_validation_execution_list,
    update_validation,
    update_validation_execution,
)
from tests.modules.quality.validation_migration import reset_validation_records_table


@pytest.fixture(autouse=True)
async def _prepare_validation_records_table(db_session: AsyncSession) -> Any:
    await reset_validation_records_table(db_session)

    yield

    await reset_validation_records_table(db_session)


@pytest.mark.anyio
async def test_create_validation_service_returns_validation_type(
    db_session: AsyncSession,
) -> None:
    created = await create_validation(
        db_session,
        CreateValidationRequest(
            validation_type="cleaning_validation",
            record_code="VAL-2026-201",
            title="洁净区清洁验证",
        ),
        "system",
    )

    assert created["record_code"] == "VAL-2026-201"
    assert created["validation_type"] == "cleaning_validation"

    execution_rows = await get_validation_execution_list(
        db_session,
        validation_type="cleaning_validation",
        page=1,
        page_size=20,
    )
    assert execution_rows["total"] == 1
    assert execution_rows["items"][0]["master_validation_id"] == created["id"]
    assert execution_rows["items"][0]["title"] == "洁净区清洁验证"


@pytest.mark.anyio
async def test_create_validation_service_rejects_duplicate_record_code(
    db_session: AsyncSession,
) -> None:
    await create_validation(
        db_session,
        CreateValidationRequest(
            validation_type="process_validation",
            record_code="VAL-2026-202",
            title="首次工艺验证",
        ),
        "system",
    )

    with pytest.raises(ValueError, match="验证记录编号已存在"):
        await create_validation(
            db_session,
            CreateValidationRequest(
                validation_type="process_validation",
                record_code="VAL-2026-202",
                title="重复编号工艺验证",
            ),
            "system",
        )


@pytest.mark.anyio
async def test_update_validation_service_persists_changes(
    db_session: AsyncSession,
) -> None:
    record = ValidationRecord(
        id=uuid.uuid4(),
        record_type="equipment_qualification",
        record_code="VAL-2026-203",
        title="原始设备确认",
        status="draft",
    )
    db_session.add(record)
    await db_session.commit()

    updated = await update_validation(
        db_session,
        record.id,
        UpdateValidationRequest(
            validation_type="process_validation",
            title="更新后的工艺验证",
            status="approved",
        ),
        "system",
    )

    assert updated["validation_type"] == "process_validation"
    assert updated["title"] == "更新后的工艺验证"
    assert updated["status"] == "approved"

    detail = await get_validation_detail(db_session, record.id)
    assert detail.validation_type == "process_validation"

    process_rows = await get_validation_execution_list(
        db_session,
        validation_type="process_validation",
        page=1,
        page_size=20,
    )
    equipment_rows = await get_validation_execution_list(
        db_session,
        validation_type="equipment_qualification",
        page=1,
        page_size=20,
    )
    assert process_rows["total"] == 1
    assert process_rows["items"][0]["master_validation_id"] == record.id
    assert process_rows["items"][0]["title"] == "更新后的工艺验证"
    assert equipment_rows["total"] == 0


@pytest.mark.anyio
async def test_update_validation_execution_service_updates_child_fields(
    db_session: AsyncSession,
) -> None:
    created = await create_validation(
        db_session,
        CreateValidationRequest(
            validation_type="other_validation",
            record_code="VAL-2026-205",
            title="其他验证跟踪",
            department="质量部",
        ),
        "system",
    )

    updated_execution = await update_validation_execution(
        db_session,
        validation_type="other_validation",
        record_id=created["id"],
        data=UpdateValidationExecutionRequest(
            plan_name="年度再验证方案",
            plan_code="PLAN-205",
            report_no="REPORT-205",
            revalidation_cycle_years=2,
        ),
        user_id="system",
    )
    assert updated_execution["plan_name"] == "年度再验证方案"
    assert updated_execution["plan_code"] == "PLAN-205"
    assert updated_execution["report_no"] == "REPORT-205"
    assert updated_execution["revalidation_cycle_years"] == 2


@pytest.mark.anyio
@pytest.mark.parametrize("master_state", ["missing", "deleted", "wrong_type"])
async def test_unavailable_master_blocks_execution_write_and_list(
    db_session: AsyncSession, master_state: str
) -> None:
    master_id = uuid.uuid4()
    execution = ProcessValidationRecord(
        master_validation_id=master_id,
        title="存量工艺验证",
        report_no="ORIGINAL",
    )
    db_session.add(execution)
    if master_state != "missing":
        db_session.add(
            ValidationRecord(
                id=master_id,
                record_type=(
                    "equipment_qualification"
                    if master_state == "wrong_type"
                    else "process_validation"
                ),
                record_code=f"ORPHAN-{master_id}",
                title="存量验证主记录",
                is_deleted=master_state == "deleted",
            )
        )
    await db_session.commit()

    rows = await get_validation_execution_list(
        db_session, validation_type="process_validation"
    )
    assert rows["total"] == 0
    with pytest.raises(NotFoundException):
        await update_validation_execution(
            db_session,
            validation_type="process_validation",
            record_id=execution.id,
            data=UpdateValidationExecutionRequest(report_no="REJECTED"),
            user_id=str(uuid.uuid4()),
        )
    assert execution.report_no == "ORIGINAL"
    assert execution.updated_by is None


@pytest.mark.anyio
async def test_master_edits_and_type_round_trip_keep_execution_fields(
    db_session: AsyncSession,
) -> None:
    created = await create_validation(
        db_session,
        CreateValidationRequest(
            validation_type="equipment_qualification",
            record_code="VAL-ROUND-TRIP",
            title="初始设备确认",
            department="质量部",
            plan_name="主计划初始方案",
        ),
        "system",
    )
    master_id = created["id"]
    execution_actor = uuid.uuid4()
    execution = await update_validation_execution(
        db_session,
        validation_type="equipment_qualification",
        record_id=master_id,
        data=UpdateValidationExecutionRequest(
            plan_name="执行台账方案", report_no="EXECUTION-REPORT"
        ),
        user_id=str(execution_actor),
    )
    await update_validation(
        db_session,
        master_id,
        UpdateValidationRequest(status="approved"),
        str(uuid.uuid4()),
    )
    equipment = await get_execution_record_by_master_id(
        db_session, "equipment_qualification", master_id
    )
    assert equipment is not None and equipment.updated_by == execution_actor
    assert equipment.plan_name == "执行台账方案"
    assert equipment.report_no == "EXECUTION-REPORT"

    await update_validation(
        db_session,
        master_id,
        UpdateValidationRequest(
            validation_type="process_validation", title="切换为工艺验证"
        ),
        "system",
    )
    assert (
        await get_execution_record_by_master_id(
            db_session, "equipment_qualification", master_id
        )
        is None
    )
    await update_validation(
        db_session,
        master_id,
        UpdateValidationRequest(validation_type="standalone_plan"),
        "system",
    )
    retired = await get_execution_record_by_master_id(
        db_session, "process_validation", master_id, include_deleted=True
    )
    assert retired is not None and retired.is_deleted

    await update_validation(
        db_session,
        master_id,
        UpdateValidationRequest(
            validation_type="equipment_qualification",
            title="恢复设备确认",
            department="生产部",
            plan_name=None,
        ),
        "system",
    )
    rows = await get_validation_execution_list(
        db_session, validation_type="equipment_qualification", department="生产部"
    )
    assert rows["total"] == 1
    item = rows["items"][0]
    assert item["id"] == execution["id"]
    assert item["title"] == "恢复设备确认"
    assert item["status"] == "approved"
    assert item["plan_name"] is None
    assert item["report_no"] == "EXECUTION-REPORT"


@pytest.mark.anyio
async def test_execution_write_waits_for_master_and_respects_committed_deletion(
    db_session: AsyncSession,
) -> None:
    created = await create_validation(
        db_session,
        CreateValidationRequest(
            validation_type="process_validation",
            record_code="VAL-LOCK",
            title="并发验证记录",
            report_no="BEFORE",
        ),
        "system",
    )
    master_id = created["id"]
    locked = await get_validation_by_id(db_session, master_id, for_update=True)
    assert locked is not None

    async with AsyncSession(bind=db_session.bind, expire_on_commit=False) as concurrent:
        await concurrent.execute(text("SET LOCAL lock_timeout = '500ms'"))
        update_args = {
            "validation_type": "process_validation",
            "record_id": master_id,
            "data": UpdateValidationExecutionRequest(report_no="AFTER"),
            "user_id": "system",
        }
        with pytest.raises(DBAPIError) as blocked:
            await update_validation_execution(concurrent, **update_args)
        assert getattr(blocked.value.orig, "sqlstate", None) == "55P03"
        await concurrent.rollback()

        await delete_validation(db_session, master_id)
        with pytest.raises(NotFoundException):
            await update_validation_execution(concurrent, **update_args)
        execution = await get_execution_record_by_master_id(
            concurrent, "process_validation", master_id, include_deleted=True
        )
        assert execution is not None and execution.is_deleted
        assert execution.report_no == "BEFORE"


@pytest.mark.anyio
async def test_delete_validation_service_soft_deletes_record(
    db_session: AsyncSession,
) -> None:
    record = ValidationRecord(
        id=uuid.uuid4(),
        record_type="equipment_qualification",
        record_code="VAL-2026-204",
        title="待删除验证",
    )
    db_session.add(record)
    await db_session.commit()

    result = await delete_validation(db_session, record.id)
    assert result["success"] is True

    execution_rows = await get_validation_execution_list(
        db_session,
        validation_type="equipment_qualification",
        page=1,
        page_size=20,
    )
    assert execution_rows["total"] == 0

    with pytest.raises(ValueError, match="not found"):
        await get_validation_detail(db_session, record.id)
