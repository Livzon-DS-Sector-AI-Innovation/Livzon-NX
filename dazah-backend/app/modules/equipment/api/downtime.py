"""Downtime events and confirmed batch impacts under the existing page grants."""

from collections import defaultdict
from datetime import UTC, date, datetime, time
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.response import success_response
from app.modules.equipment.api.workshop_params import (
    DowntimeWorkshopQuery,
    OptionalDowntimeWorkshopQuery,
)
from app.modules.equipment.downtime_public import downtime_workshops
from app.modules.equipment.models.downtime import DowntimeEvent, DowntimeImpact
from app.modules.equipment.models.equipment import Equipment
from app.modules.equipment.models.repair_ledger import RepairRecord
from app.modules.equipment.page_scope import require_workshop, scoped_workshops
from app.modules.equipment.schemas.downtime import (
    DowntimeCreate,
    DowntimeEquipment,
    DowntimeList,
    DowntimeOut,
    DowntimeUpdate,
    ImpactConfirmation,
    ImpactOut,
)
from app.modules.equipment.service.downtime import (
    as_event,
    event_for_write,
    stopped_minutes,
    validate_interval,
)
from app.modules.production.public_api import (
    SHANGHAI,
    BatchCandidate,
    batch_member_numbers,
    batch_summary,
    find_batch_record,
    find_downtime_candidates,
    visible_batch_products,
)
from app.platform.audit.service import record_audit_log
from app.platform.identity.deps import CurrentUser, require_current_user
from app.platform.identity.models import User
from app.shared.schemas import ApiResponseEnvelope

router = APIRouter(prefix="/repair/downtime")


async def _require_downtime_operator(
    db: AsyncSession, actor: User, workshop: str
) -> None:
    require_workshop(workshop)
    authorized = await downtime_workshops(db, actor, write=True)
    if authorized is not None and workshop not in authorized:
        raise HTTPException(403, "当前账号无权操作该车间的停机记录")


@router.get(
    "/equipment",
    response_model=ApiResponseEnvelope[list[DowntimeEquipment]],
    summary="按车间查找可登记停机的设备",
)
async def downtime_equipment(
    workshop: DowntimeWorkshopQuery,
    keyword: str = Query("", max_length=64),
    db: AsyncSession = Depends(get_db),
    actor: User = Depends(require_current_user),
) -> object:
    require_workshop(workshop)
    query = select(Equipment).where(
        Equipment.workshop_code == workshop,
        Equipment.is_deleted.is_(False),
    )
    if keyword.strip():
        query = query.where(
            or_(
                Equipment.name.icontains(keyword.strip(), autoescape=True),
                Equipment.equipment_no.icontains(keyword.strip(), autoescape=True),
            )
        )
    rows = await db.scalars(query.order_by(Equipment.equipment_no).limit(60))
    return success_response(
        [DowntimeEquipment.model_validate(row).model_dump(mode="json") for row in rows]
    )


@router.get(
    "",
    response_model=ApiResponseEnvelope[DowntimeList],
    summary="查询设备停机及生产影响",
)
async def list_downtime(
    month: date,
    workshop: OptionalDowntimeWorkshopQuery = None,
    equipment_id: UUID | None = None,
    state: Literal["open", "closed"] | None = None,
    event_id: UUID | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    actor: User = Depends(require_current_user),
) -> object:
    workshops = scoped_workshops([workshop] if workshop else None)
    if month.year == 9999 and month.month == 12:
        raise HTTPException(422, "请选择有效的统计月份")
    start = datetime.combine(month.replace(day=1), time.min, SHANGHAI)
    end = (
        start.replace(year=start.year + 1, month=1)
        if start.month == 12
        else start.replace(month=start.month + 1)
    )
    now = datetime.now(UTC)
    conditions = [
        DowntimeEvent.is_deleted.is_(False),
        DowntimeEvent.started_at < end,
        func.coalesce(DowntimeEvent.ended_at, now) > start,
    ]
    if workshops is not None:
        conditions.append(DowntimeEvent.workshop_code.in_(workshops))
    if equipment_id:
        conditions.append(DowntimeEvent.equipment_id == equipment_id)
    if state:
        conditions.append(
            DowntimeEvent.ended_at.is_(None)
            if state == "open"
            else DowntimeEvent.ended_at.is_not(None)
        )
    if event_id:
        conditions.append(DowntimeEvent.id == event_id)
    rows = list(
        await db.scalars(
            select(DowntimeEvent)
            .where(*conditions)
            .order_by(DowntimeEvent.started_at.desc(), DowntimeEvent.id)
        )
    )
    products = await visible_batch_products(db, actor)
    impacts: dict[UUID, list[DowntimeImpact]] = defaultdict(list)
    if rows and products:
        query = select(DowntimeImpact).where(
            DowntimeImpact.event_id.in_([row.id for row in rows]),
            DowntimeImpact.product.in_(products),
            DowntimeImpact.is_deleted.is_(False),
        )
        for impact in await db.scalars(query):
            impacts[impact.event_id].append(impact)
    affected = [
        item for group in impacts.values() for item in group if item.outcome != "none"
    ]
    affected_batches = {
        (item.product, number)
        for item in affected
        for number in batch_member_numbers(item.batch_no)
    }
    pending_batches = {
        (item.product, number)
        for item in affected
        if item.loss_kg is None
        for number in batch_member_numbers(item.batch_no)
    }
    confirmed_lost_batches = {
        (item.product, number)
        for item in affected
        if item.loss_kg is not None and item.loss_kg > 0
        for number in batch_member_numbers(item.batch_no)
    }
    loss_query = (
        select(DowntimeImpact)
        .join(DowntimeEvent)
        .where(
            DowntimeImpact.is_deleted.is_(False),
            DowntimeEvent.is_deleted.is_(False),
            DowntimeImpact.product.in_(products),
            DowntimeImpact.loss_confirmed_at >= start,
            DowntimeImpact.loss_confirmed_at < end,
        )
    )
    if workshops is not None:
        loss_query = loss_query.where(DowntimeEvent.workshop_code.in_(workshops))
    if state:
        condition = (
            DowntimeEvent.ended_at.is_(None)
            if state == "open"
            else DowntimeEvent.ended_at.is_not(None)
        )
        loss_query = loss_query.where(condition)
    if equipment_id:
        loss_query = loss_query.where(DowntimeEvent.equipment_id == equipment_id)
    if event_id:
        loss_query = loss_query.where(DowntimeEvent.id == event_id)
    losses = [
        item.loss_kg
        for item in await db.scalars(loss_query)
        if item.loss_kg is not None
    ]
    offset = (page - 1) * page_size
    result = DowntimeList(
        items=[
            as_event(row, impacts[row.id]) for row in rows[offset : offset + page_size]
        ],
        total=len(rows),
        event_count=len(rows),
        stopped_minutes=stopped_minutes(rows, start, end, now),
        confirmed_batches=len(affected_batches),
        confirmed_loss_kg=round(sum(losses), 6) if losses else None,
        pending_losses=len(pending_batches - confirmed_lost_batches),
    )
    return success_response(result.model_dump(mode="json"))


@router.post(
    "", response_model=ApiResponseEnvelope[DowntimeOut], summary="登记设备停机"
)
async def create_downtime(
    body: DowntimeCreate,
    db: AsyncSession = Depends(get_db),
    actor: User = Depends(require_current_user),
) -> object:
    validate_interval(body.started_at, body.ended_at, datetime.now(UTC))
    equipment = await db.get(Equipment, body.equipment_id, with_for_update=True)
    if equipment is None or equipment.is_deleted:
        raise HTTPException(404, "设备不存在")
    await _require_downtime_operator(db, actor, equipment.workshop_code)
    if body.repair_id:
        repair = await db.get(RepairRecord, body.repair_id)
        if (
            not repair
            or repair.is_deleted
            or repair.workshop_code != equipment.workshop_code
        ):
            raise HTTPException(422, "请选择同车间的检修记录")
    existing = await db.scalar(
        select(DowntimeEvent).where(
            DowntimeEvent.equipment_id == equipment.id,
            DowntimeEvent.started_at == body.started_at,
            DowntimeEvent.is_deleted.is_(False),
        )
    )
    if existing:
        if (existing.ended_at, existing.reason, existing.repair_id) == (
            body.ended_at,
            body.reason,
            body.repair_id,
        ):
            return success_response(as_event(existing, []).model_dump(mode="json"))
        raise HTTPException(409, "该设备在这个时间已有停机记录，请打开原记录更新")
    row = DowntimeEvent(
        **body.model_dump(),
        workshop_code=equipment.workshop_code,
        equipment_name=equipment.name,
        revision=1,
        created_by=actor.id,
    )
    db.add(row)
    await db.flush()
    result = as_event(row, [])
    await record_audit_log(
        db,
        action="equipment_downtime_create",
        user_id=actor.id,
        resource_type="equipment_downtime",
        resource_id=row.id,
        new_value=result.model_dump(mode="json"),
    )
    await db.commit()
    return success_response(result.model_dump(mode="json"))


@router.put(
    "/{event_id}",
    response_model=ApiResponseEnvelope[DowntimeOut],
    summary="更新停机时间与恢复状态",
)
async def update_downtime(
    event_id: UUID,
    body: DowntimeUpdate,
    db: AsyncSession = Depends(get_db),
    actor: User = Depends(require_current_user),
) -> object:
    row = await event_for_write(db, event_id, body.expected_revision)
    await _require_downtime_operator(db, actor, row.workshop_code)
    validate_interval(body.started_at, body.ended_at, datetime.now(UTC))
    if body.started_at != row.started_at:
        await db.get(Equipment, row.equipment_id, with_for_update=True)
        duplicate = await db.scalar(
            select(DowntimeEvent.id).where(
                DowntimeEvent.equipment_id == row.equipment_id,
                DowntimeEvent.started_at == body.started_at,
                DowntimeEvent.id != row.id,
                DowntimeEvent.is_deleted.is_(False),
            )
        )
        if duplicate:
            raise HTTPException(409, "该设备在这个时间已有停机记录")
    before = as_event(row, []).model_dump(mode="json")
    row.started_at, row.ended_at, row.reason = (
        body.started_at,
        body.ended_at,
        body.reason,
    )
    row.updated_by = actor.id
    row.revision += 1
    result = as_event(row, [])
    await record_audit_log(
        db,
        action="equipment_downtime_update",
        user_id=actor.id,
        resource_type="equipment_downtime",
        resource_id=row.id,
        old_value=before,
        new_value=result.model_dump(mode="json"),
    )
    await db.commit()
    return success_response(result.model_dump(mode="json"))


@router.get(
    "/{event_id}/candidates",
    response_model=ApiResponseEnvelope[list[BatchCandidate]],
    summary="查找可能受停机影响的批次",
)
async def candidates(
    event_id: UUID,
    db: AsyncSession = Depends(get_db),
    actor: User = Depends(require_current_user),
) -> object:
    row = await db.get(DowntimeEvent, event_id)
    if row is None or row.is_deleted:
        raise HTTPException(404, "停机记录不存在")
    require_workshop(row.workshop_code)
    equipment = await db.get(Equipment, row.equipment_id)
    keys = {row.equipment_name}
    if equipment:
        keys.add(equipment.equipment_no)
    result = await find_downtime_candidates(
        db,
        await visible_batch_products(db, actor),
        row.workshop_code,
        keys,
        row.started_at,
        row.ended_at or datetime.now(UTC),
    )
    return success_response([item.model_dump(mode="json") for item in result])


@router.put(
    "/{event_id}/impact",
    response_model=ApiResponseEnvelope[DowntimeOut],
    summary="确认停机对单批的生产影响",
)
async def confirm_impact(
    event_id: UUID,
    body: ImpactConfirmation,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = None,
) -> object:
    if current_user is None:
        raise HTTPException(401, "请先登录")
    if body.product not in await visible_batch_products(db, current_user, write=True):
        raise HTTPException(403, "需要该产品的历史记录操作权限及发酵查询权限")
    row = await event_for_write(db, event_id, body.expected_revision)
    await _require_downtime_operator(db, current_user, row.workshop_code)
    if body.outcome == "none" and body.loss_kg not in (None, 0):
        raise HTTPException(422, "无影响的批次只能登记为无损失")
    batches = await batch_summary(db, body.product)
    if find_batch_record(batches, body.batch_no) is None:
        raise HTTPException(404, "未找到所选产品的完整批号")
    impact = await db.scalar(
        select(DowntimeImpact).where(
            DowntimeImpact.event_id == row.id,
            DowntimeImpact.product == body.product,
            DowntimeImpact.batch_no == body.batch_no,
        )
    )
    if body.loss_kg is not None and body.loss_kg > 0:
        await db.execute(
            select(
                func.pg_advisory_xact_lock(
                    func.hashtextextended("downtime-loss:" + body.product, 0)
                )
            )
        )
        other_losses = await db.scalars(
            select(DowntimeImpact).where(
                DowntimeImpact.product == body.product,
                DowntimeImpact.is_deleted.is_(False),
                DowntimeImpact.loss_kg > 0,
            )
        )
        members = batch_member_numbers(body.batch_no)
        if any(
            (impact is None or other.id != impact.id)
            and members.intersection(batch_member_numbers(other.batch_no))
            for other in other_losses
        ):
            raise HTTPException(409, "本批或其合录批已有确认损失，请在原停机记录核对")
    before = (
        ImpactOut.model_validate(impact).model_dump(mode="json") if impact else None
    )
    if impact is None:
        impact = DowntimeImpact(
            event_id=row.id,
            product=body.product,
            batch_no=body.batch_no,
            created_by=current_user.id,
        )
        db.add(impact)
    impact.outcome = body.outcome
    impact.note = body.note
    amount = 0.0 if body.outcome == "none" else body.loss_kg
    if amount is None:
        impact.loss_confirmed_at = None
    elif impact.loss_confirmed_at is None:
        impact.loss_confirmed_at = datetime.now(UTC)
    impact.loss_kg = amount
    impact.confirmed_by = current_user.name
    impact.updated_by = current_user.id
    row.updated_by = current_user.id
    row.revision += 1
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(409, "此批次已有确认的损失，请在原停机记录中核对") from exc
    result = as_event(row, [impact])
    await record_audit_log(
        db,
        action="equipment_downtime_confirm_impact",
        user_id=current_user.id,
        resource_type="equipment_downtime",
        resource_id=row.id,
        old_value=before,
        new_value=ImpactOut.model_validate(impact).model_dump(mode="json"),
    )
    await db.commit()
    return success_response(result.model_dump(mode="json"))
