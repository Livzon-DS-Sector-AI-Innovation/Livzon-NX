"""Procurement-owned evidence and transaction for the replenishment pilot."""

import hashlib
import json
from datetime import datetime
from decimal import Decimal
from typing import Literal, TypedDict
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import String, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.agent.event_service import DomainEventEnvelope
from app.modules.agent.public_api import publish_domain_event

from .models import PurchaseRequest, PurchaseRequestItem
from .page_access import assert_request_scope
from .schemas import (
    PurchaseRequestCategory,
    PurchaseRequestCreate,
    PurchaseRequestItemInput,
    PurchaseRequestResponse,
)
from .service import (
    create_purchase_request,
    get_purchase_request,
    submit_purchase_request,
)


class BasisInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    material_code: str = Field(min_length=1, max_length=64)
    department: str = Field(min_length=1, max_length=200)


class ReplenishmentCommit(BasisInput):
    unit: str = Field(min_length=1, max_length=64)
    material_name: str = Field(min_length=1, max_length=255)
    quantity: Decimal = Field(gt=0, max_digits=14, decimal_places=4)
    unit_price: Decimal = Field(gt=0, max_digits=14, decimal_places=4)
    open_requested: Decimal = Field(ge=0)
    purchase_basis: str = Field(pattern="^[a-f0-9]{64}$")
    strategy: Literal["conservative"]


class BasisLine(TypedDict):
    request_id: str
    status: str
    updated_at: str
    quantity: str
    unit: str


class ReplenishmentBasis(TypedDict):
    lines: list[BasisLine]
    version: str


async def read_basis(db: AsyncSession, data: BasisInput) -> ReplenishmentBasis:
    await assert_request_scope(
        db,
        category=PurchaseRequestCategory.raw_auxiliary.value,
        department=data.department,
    )
    rows = (
        await db.execute(
            select(
                PurchaseRequest.id,
                PurchaseRequest.status,
                PurchaseRequest.updated_at,
                PurchaseRequestItem.quantity,
                PurchaseRequestItem.unit,
            )
            .join(
                PurchaseRequestItem,
                PurchaseRequestItem.purchase_request_id
                == cast(PurchaseRequest.id, String),
            )
            .where(
                PurchaseRequest.request_department == data.department,
                PurchaseRequest.category == PurchaseRequestCategory.raw_auxiliary.value,
                PurchaseRequest.is_deleted.is_(False),
                PurchaseRequestItem.is_deleted.is_(False),
                PurchaseRequestItem.material_code == data.material_code,
                PurchaseRequest.status != "rejected",
            )
            .order_by(PurchaseRequest.id, PurchaseRequestItem.id)
            .limit(201)
        )
    ).all()
    if len(rows) > 200:
        raise HTTPException(409, "采购记录超过本次补货核对上限")
    lines: list[BasisLine] = [
        {
            "request_id": str(request_id),
            "status": status,
            "updated_at": updated_at.isoformat(),
            "quantity": str(quantity),
            "unit": unit,
        }
        for request_id, status, updated_at, quantity, unit in rows
    ]
    version = hashlib.sha256(json.dumps(lines, sort_keys=True).encode()).hexdigest()
    return {"lines": lines, "version": version}


async def commit_replenishment(
    db: AsyncSession,
    data: ReplenishmentCommit,
    *,
    action_id: UUID,
    trace_id: UUID,
) -> PurchaseRequestResponse:
    await assert_request_scope(
        db,
        category=PurchaseRequestCategory.raw_auxiliary.value,
        department=data.department,
    )
    lock_key = f"agent-replenishment:{data.department}:{data.material_code}"
    await db.execute(
        select(func.pg_advisory_xact_lock(func.hashtextextended(lock_key, 0)))
    )
    previous = await db.get(PurchaseRequest, action_id)
    if previous is not None:
        return await get_purchase_request(db, action_id)
    fresh = await read_basis(db, data)
    if fresh["version"] != data.purchase_basis:
        raise HTTPException(409, "已有采购申请发生变化，请重新核对")
    lines = fresh["lines"]
    if any(line["unit"] != data.unit or line["status"] == "approved" for line in lines):
        raise HTTPException(409, "采购在途数量或单位需要重新核对")
    if (
        sum((Decimal(line["quantity"]) for line in lines), Decimal(0))
        != data.open_requested
    ):
        raise HTTPException(409, "已有采购申请发生变化，请重新核对")
    payload = PurchaseRequestCreate(
        category=PurchaseRequestCategory.raw_auxiliary,
        request_department=data.department,
        request_date=datetime.now(ZoneInfo("Asia/Shanghai")).date(),
        items=[
            PurchaseRequestItemInput(
                product_name=data.material_name,
                material_description=data.material_name,
                material_code=data.material_code,
                quantity=data.quantity,
                unit=data.unit,
                unit_price=data.unit_price,
            )
        ],
    )
    created = await create_purchase_request(db, payload, request_id=action_id)
    submitted = await submit_purchase_request(db, created.id)
    await publish_domain_event(
        db,
        envelope=DomainEventEnvelope(
            source_module="procurement",
            event_type="procurement.replenishment.submitted.v1",
            event_version="v1",
            subject_type="purchase_request",
            subject_id=str(submitted.id),
            idempotency_key=f"procurement.replenishment:{action_id}",
            correlation_id=trace_id,
            payload={"request_id": str(submitted.id), "status": submitted.status},
        ),
    )
    return submitted
