"""Validation execution child repositories."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.core.exceptions import AppException
from app.modules.quality.models.validation_execution_record import (
    CleaningValidationRecord,
    EquipmentQualificationRecord,
    OtherValidationRecord,
    ProcessValidationRecord,
    ValidationExecutionRecordBase,
)
from app.modules.quality.models.validation_record import ValidationRecord

ExecutionModel = type[ValidationExecutionRecordBase]

EXECUTION_MODEL_MAP: dict[str, ExecutionModel] = {
    "equipment_qualification": EquipmentQualificationRecord,
    "process_validation": ProcessValidationRecord,
    "cleaning_validation": CleaningValidationRecord,
    "other_validation": OtherValidationRecord,
}

_MASTER_FIELDS = ("title", "product_codes", "department")
_EXECUTION_FIELDS = (
    "group_chat",
    "participants",
    "owner_name",
    "plan_name",
    "plan_code",
    "drafted_at",
    "approved_at",
    "report_no",
    "drafted_at_1",
    "approved_at_1",
    "revalidation_cycle_years",
)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def get_execution_model(validation_type: str) -> ExecutionModel:
    model = EXECUTION_MODEL_MAP.get(validation_type)
    if model is None:
        raise AppException(message=f"Unsupported validation type: {validation_type}")
    return model


def _build_execution_payload(master: ValidationRecord) -> dict[str, Any]:
    return {
        "id": master.id,
        "master_validation_id": master.id,
        **{
            field: getattr(master, field)
            for field in (*_MASTER_FIELDS, *_EXECUTION_FIELDS)
        },
        "created_at": master.created_at,
        "updated_at": master.updated_at,
        "created_by": master.created_by,
        "updated_by": master.updated_by,
        "is_deleted": master.is_deleted,
    }


async def get_execution_record_for_update(
    db: AsyncSession,
    validation_type: str,
    record_id: uuid.UUID,
) -> tuple[ValidationExecutionRecordBase, ValidationRecord] | None:
    model = get_execution_model(validation_type)
    master_id = (
        select(model.master_validation_id)
        .where(model.id == record_id, model.is_deleted.is_(False))
        .scalar_subquery()
    )
    # This is the same lock order used when changing or deleting a master.
    master = await db.scalar(
        select(ValidationRecord)
        .where(
            ValidationRecord.id == master_id,
            ValidationRecord.record_type == validation_type,
            ValidationRecord.is_deleted.is_(False),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if master is None:
        return None
    record = await db.scalar(
        select(model)
        .where(
            model.id == record_id,
            model.master_validation_id == master.id,
            model.is_deleted.is_(False),
        )
        .execution_options(populate_existing=True)
    )
    return (record, master) if record is not None else None


async def get_execution_record_by_master_id(
    db: AsyncSession,
    validation_type: str,
    master_validation_id: uuid.UUID,
    *,
    include_deleted: bool = False,
) -> ValidationExecutionRecordBase | None:
    model = get_execution_model(validation_type)
    query = select(model).where(model.master_validation_id == master_validation_id)
    if not include_deleted:
        query = query.where(model.is_deleted.is_(False))
    result = await db.execute(query.execution_options(populate_existing=True))
    return result.scalar_one_or_none()


async def upsert_execution_record_from_master(
    db: AsyncSession,
    master: ValidationRecord,
    *,
    changed_fields: set[str] | None = None,
) -> ValidationExecutionRecordBase | None:
    validation_type = master.record_type
    await delete_execution_records_except(
        db, master.id, keep_type=validation_type, updated_by=master.updated_by
    )
    if validation_type not in EXECUTION_MODEL_MAP:
        return None

    model = get_execution_model(validation_type)
    record = await get_execution_record_by_master_id(
        db, validation_type, master.id, include_deleted=True
    )
    if record is None:
        record = model(**_build_execution_payload(master))
        db.add(record)
    else:
        # An unrelated master edit must retain the execution ledger's entries.
        shared_fields = changed_fields or set()
        changes = {
            field: getattr(master, field)
            for field in (*_MASTER_FIELDS, *_EXECUTION_FIELDS)
            if (field in _MASTER_FIELDS or field in shared_fields)
            and getattr(record, field) != getattr(master, field)
        }
        if record.is_deleted or changes:
            for field, value in changes.items():
                setattr(record, field, value)
            record.is_deleted = False
            record.updated_by = master.updated_by
    await db.flush()
    # upsert 后 select re-fetch（规范：禁止 db.refresh()）
    result = await db.execute(select(model).where(model.id == record.id))
    return result.scalar_one()


async def delete_execution_records_except(
    db: AsyncSession,
    master_validation_id: uuid.UUID,
    *,
    keep_type: str | None = None,
    updated_by: uuid.UUID | None = None,
) -> None:
    for validation_type, model in EXECUTION_MODEL_MAP.items():
        if keep_type and validation_type == keep_type:
            continue
        result = await db.execute(
            select(model)
            .where(
                model.master_validation_id == master_validation_id,
                model.is_deleted.is_(False),
            )
            .execution_options(populate_existing=True)
        )
        record = result.scalar_one_or_none()
        if record is not None:
            record.is_deleted = True
            if updated_by is not None:
                record.updated_by = updated_by
    await db.flush()


async def delete_execution_records_for_master(
    db: AsyncSession,
    master_validation_id: uuid.UUID,
    *,
    updated_by: uuid.UUID | None = None,
) -> None:
    await delete_execution_records_except(
        db, master_validation_id, updated_by=updated_by
    )


async def update_execution_record(
    db: AsyncSession,
    validation_type: str,
    record: ValidationExecutionRecordBase,
    data: dict[str, Any],
) -> ValidationExecutionRecordBase:
    model = get_execution_model(validation_type)
    for field, value in data.items():
        setattr(record, field, value)
    await db.flush()
    # UPDATE 后必须 select re-fetch（规范：禁止 db.refresh()）
    result = await db.execute(select(model).where(model.id == record.id))
    return result.scalar_one()


async def list_execution_records(
    db: AsyncSession,
    *,
    validation_type: str,
    status: str | None = None,
    keyword: str | None = None,
    department: str | None = None,
    drafted_at_from: str | None = None,
    drafted_at_to: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[tuple[ValidationExecutionRecordBase, ValidationRecord]], int]:
    model = get_execution_model(validation_type)
    active = (
        model.is_deleted.is_(False),
        ValidationRecord.is_deleted.is_(False),
        ValidationRecord.record_type == validation_type,
    )
    query = (
        select(model, ValidationRecord)
        .join(ValidationRecord, ValidationRecord.id == model.master_validation_id)
        .where(*active)
    )
    count_query = (
        select(func.count())
        .select_from(model)
        .join(ValidationRecord, ValidationRecord.id == model.master_validation_id)
        .where(*active)
    )

    filters = []
    if status:
        filters.append(ValidationRecord.status == status)
    if department:
        filters.append(ValidationRecord.department == department)
    if keyword:
        pattern = f"%{_escape_like(keyword)}%"
        filters.append(
            or_(
                ValidationRecord.title.ilike(pattern),
                ValidationRecord.department.ilike(pattern),
                model.plan_name.ilike(pattern),
                model.plan_code.ilike(pattern),
                model.report_no.ilike(pattern),
            )
        )
    drafted_from = _parse_date(drafted_at_from)
    if drafted_from:
        filters.append(model.drafted_at >= drafted_from)
    drafted_to = _parse_date(drafted_at_to)
    if drafted_to:
        filters.append(model.drafted_at <= drafted_to)

    for condition in filters:
        query = query.where(condition)
        count_query = count_query.where(condition)

    query = (
        query.order_by(
            _coalesce_datetime(model.updated_at, ValidationRecord.updated_at).desc(),
            model.id,
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
    )

    total = (await db.execute(count_query)).scalar_one()
    rows = (await db.execute(query)).all()
    return [(row[0], row[1]) for row in rows], total


def _coalesce_datetime(
    primary: InstrumentedAttribute[Any],
    fallback: InstrumentedAttribute[Any],
) -> Any:
    return func.coalesce(primary, fallback)
