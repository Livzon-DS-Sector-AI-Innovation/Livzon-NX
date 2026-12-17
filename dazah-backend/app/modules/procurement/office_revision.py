"""Review and correct quantities on a rejected office purchase request."""

from datetime import datetime
from decimal import Decimal
from hashlib import sha256
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import String, cast, select
from sqlalchemy.ext.asyncio import AsyncSession

from .error_contract import ProcurementOperationError
from .models import PurchaseRequest, PurchaseRequestItem
from .repository import PurchaseRequestRepository
from .request_amounts import calculate_purchase_line_amount, normalize_purchase_amount
from .schemas import (
    PurchaseApprovalResult,
    PurchaseRequestCategory,
    PurchaseRequestItemResponse,
    PurchaseRequestResponse,
    PurchaseRequestStatus,
)
from .service import get_purchase_request


class OfficeQuantityEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sequence: int = Field(ge=1, description="原采购申请明细序号")
    quantity: Decimal = Field(
        gt=0, max_digits=18, decimal_places=4, description="明确指定的新数量",
    )


class OfficeRevisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: UUID = Field(description="原采购申请编号")
    edits: list[OfficeQuantityEdit] = Field(
        default_factory=list, max_length=12, description="只查询原单时留空"
    )

    @field_validator("edits")
    @classmethod
    def distinct_sequences(
        cls, edits: list[OfficeQuantityEdit],
    ) -> list[OfficeQuantityEdit]:
        if len({edit.sequence for edit in edits}) != len(edits):
            raise ValueError("同一明细序号只能指定一次")
        return edits


class OfficeRevisionCommit(OfficeRevisionInput):
    basis: str = Field(pattern=r"^[a-f0-9]{64}$")


class OfficeQuantityChange(BaseModel):
    id: UUID
    sequence: int
    product_name: str
    unit: str
    old_quantity: Decimal
    new_quantity: Decimal
    unit_price: Decimal
    old_amount: Decimal
    new_amount: Decimal


class OfficeRevisionReview(BaseModel):
    source: PurchaseRequestResponse
    rejection: str
    changes: list[OfficeQuantityChange] = Field(default_factory=list)
    new_total: Decimal

    def basis(self) -> str:
        return sha256(self.model_dump_json().encode()).hexdigest()


class OfficeRevisionStaleError(ProcurementOperationError):
    def __init__(self) -> None:
        super().__init__(409, "采购申请明细或状态已变化，请重新核对")


async def rejected_office_references(
    db: AsyncSession, *, owner: UUID, department: str,
    request_id: UUID | None = None,
) -> list[tuple[UUID, datetime]]:
    """Return only source references for the authenticated applicant's reminders."""
    request = PurchaseRequest
    statement = select(request.id, request.status_updated_at).where(
        request.created_by == owner,
        request.request_department == department,
        request.category == PurchaseRequestCategory.office,
        request.status == PurchaseRequestStatus.rejected,
        request.status_updated_at.is_not(None),
        request.is_deleted.is_(False),
    )
    if request_id is not None:
        statement = statement.where(request.id == request_id)
    else:
        statement = statement.where(~select(PurchaseRequestItem.id).where(
            PurchaseRequestItem.purchase_request_id == cast(request.id, String),
            PurchaseRequestItem.is_deleted.is_(False),
            PurchaseRequestItem.updated_at > request.status_updated_at,
        ).exists())
    rows = await db.execute(statement.order_by(request.id))
    return [(identifier, changed) for identifier, changed in rows.tuples() if changed]


def _quantity_change(
    item: PurchaseRequestItemResponse, quantity: Decimal,
) -> OfficeQuantityChange:
    try:
        amount = calculate_purchase_line_amount(quantity, item.unit_price)
    except ValueError as exc:
        raise ProcurementOperationError(422, f"变更后的{exc}") from exc
    return OfficeQuantityChange(
        id=item.id, sequence=item.sequence, product_name=item.product_name,
        unit=item.unit,
        old_quantity=item.quantity, new_quantity=quantity, unit_price=item.unit_price,
        old_amount=item.total_amount,
        new_amount=amount,
    )


async def review_office_revision(
    db: AsyncSession, data: OfficeRevisionInput,
) -> OfficeRevisionReview:
    try:
        source = await get_purchase_request(db, data.request_id)
    except ValueError as exc:
        raise ProcurementOperationError(404, "采购申请不存在") from exc
    if source.category != PurchaseRequestCategory.office:
        raise ProcurementOperationError(403, "此操作只处理办公用品采购申请")
    rejection = next((
        item.opinion for item in reversed(source.approvals)
        if item.result == PurchaseApprovalResult.rejected
        and item.approval_role == source.rejected_step
    ), "")
    changes = []
    if source.status == PurchaseRequestStatus.rejected:
        for edit in sorted(data.edits, key=lambda item: item.sequence):
            matches = [item for item in source.items if item.sequence == edit.sequence]
            if len(matches) != 1:
                raise ProcurementOperationError(
                    422, f"无法定位第 {edit.sequence} 条明细"
                )
            if edit.quantity != matches[0].quantity:
                changes.append(_quantity_change(matches[0], edit.quantity))
    amounts = {change.id: change.new_amount for change in changes}
    total = sum(
        (amounts.get(item.id, item.total_amount) for item in source.items), Decimal("0")
    ) if changes else source.total_amount
    try:
        total = normalize_purchase_amount(total, "变更后的申请金额")
    except ValueError as exc:
        raise ProcurementOperationError(422, str(exc)) from exc
    return OfficeRevisionReview(
        source=source, rejection=rejection, changes=changes, new_total=total,
    )


async def apply_office_revision(
    db: AsyncSession, data: OfficeRevisionCommit,
) -> UUID:
    repository = PurchaseRequestRepository(db)
    request = await repository.get_for_update(data.request_id)
    if request is None:
        raise OfficeRevisionStaleError()
    try:
        review = await review_office_revision(db, data)
    except ProcurementOperationError as exc:
        if exc.status == 422:
            raise OfficeRevisionStaleError() from exc
        raise
    if not review.changes or review.basis() != data.basis:
        raise OfficeRevisionStaleError()
    changes = {item.id: item for item in review.changes}
    for row in await repository.list_items(request.id):
        if (change := changes.get(row.id)) is not None:
            row.quantity = change.new_quantity
            row.total_amount = change.new_amount
    request.total_amount = review.new_total
    await db.flush()
    return request.id


async def office_revision_pilot_department(
    db: AsyncSession, data: BaseModel,
) -> str | None:
    if not isinstance(data, OfficeRevisionCommit):
        return None
    # Retain the source row lock through authorization and the write transaction.
    request = await PurchaseRequestRepository(db).get_for_update(data.request_id)
    if request is None or request.category != PurchaseRequestCategory.office:
        return None
    return request.request_department
