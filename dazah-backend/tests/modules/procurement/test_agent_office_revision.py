from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import update

from app.modules.procurement.error_contract import ProcurementOperationError
from app.modules.procurement.models import PurchaseRequest
from app.modules.procurement.office_revision import (
    OfficeRevisionCommit,
    OfficeRevisionInput,
    OfficeRevisionStaleError,
    apply_office_revision,
    office_revision_pilot_department,
    rejected_office_references,
    review_office_revision,
)
from app.modules.procurement.schemas import (
    PurchaseApprovalRequest,
    PurchaseApprovalResult,
    PurchaseRequestCategory,
    PurchaseRequestCreate,
    PurchaseRequestItemInput,
    PurchaseRequestStatus,
    PurchaseRequestUpdate,
)
from app.modules.procurement.service import (
    create_purchase_request,
    get_purchase_approval_workflow,
    get_purchase_request,
    reject_purchase_request,
    submit_purchase_request,
    update_purchase_request,
)
from app.platform.identity.models import User


async def rejected_office_request(db):
    request = await create_purchase_request(db, PurchaseRequestCreate(
        category=PurchaseRequestCategory.office,
        request_department=f"办公采购核对-{uuid4().hex[:8]}",
        request_date=date(2027, 1, 20),
        items=[
            PurchaseRequestItemInput(
                product_name="打印纸", quantity=Decimal("2"), unit="包",
                unit_price=Decimal("12.345"),
            ),
            PurchaseRequestItemInput(
                product_name="文件夹", quantity=Decimal("2"), unit="个",
                unit_price=Decimal("5"),
            ),
        ],
    ))
    submitted = await submit_purchase_request(db, request.id)
    return await reject_purchase_request(db, request.id, PurchaseApprovalRequest(
        approval_role=get_purchase_approval_workflow(request.category)[0],
        result=PurchaseApprovalResult.rejected, approver_name="测试审批人",
        opinion="请核对打印纸数量",
        expected_status_updated_at=submitted.status_updated_at,
    ))


async def test_office_revision_preview_and_apply_preserve_original_request(db_session):
    before = await rejected_office_request(db_session)
    data = OfficeRevisionInput.model_validate({
        "request_id": before.id, "edits": [{"sequence": 1, "quantity": "3"}],
    })
    review = await review_office_revision(db_session, data)
    assert review.rejection == "请核对打印纸数量"
    assert review.new_total == Decimal("47.04")
    assert review.changes[0].old_quantity == 2
    assert await get_purchase_request(db_session, before.id) == before
    commit = OfficeRevisionCommit(**data.model_dump(), basis=review.basis())
    assert await apply_office_revision(db_session, commit) == before.id
    after = await get_purchase_request(db_session, before.id)
    assert after.total_amount == Decimal("47.04")
    assert after.items[0].quantity == 3 and after.items[0].id == before.items[0].id
    assert after.items[1] == before.items[1]
    assert after.status == PurchaseRequestStatus.rejected
    assert after.approvals == before.approvals
    with pytest.raises(OfficeRevisionStaleError):
        await apply_office_revision(db_session, commit)
    assert await get_purchase_request(db_session, before.id) == after


async def test_rejection_reminders_require_attribution_to_the_applicant(db_session):
    rejected = await rejected_office_request(db_session)
    owner = User(name="采购待办申购人")
    db_session.add(owner)
    await db_session.flush()
    assert await rejected_office_references(
        db_session, owner=owner.id, department=rejected.request_department,
    ) == []
    await db_session.execute(update(PurchaseRequest).where(
        PurchaseRequest.id == rejected.id,
    ).values(created_by=owner.id))
    assert await rejected_office_references(
        db_session, owner=owner.id, department=rejected.request_department,
    ) == [(rejected.id, rejected.status_updated_at)]
    assert await rejected_office_references(
        db_session, owner=uuid4(), department=rejected.request_department,
    ) == []


@pytest.mark.parametrize("submit", [False, True])
async def test_office_revision_fails_closed_on_different_source(db_session, submit):
    before = await rejected_office_request(db_session)
    data = OfficeRevisionInput.model_validate({
        "request_id": before.id, "edits": [{"sequence": 1, "quantity": "3"}],
    })
    preview = await review_office_revision(db_session, data)
    if submit:
        await submit_purchase_request(db_session, before.id)
    else:
        await update_purchase_request(
            db_session, before.id,
            PurchaseRequestUpdate(attachment_note="业务人员先行修改"),
        )
    changed = await get_purchase_request(db_session, before.id)
    with pytest.raises(OfficeRevisionStaleError):
        await apply_office_revision(
            db_session, OfficeRevisionCommit(**data.model_dump(), basis=preview.basis())
        )
    assert await get_purchase_request(db_session, before.id) == changed


def test_office_revision_rejects_duplicate_lines():
    with pytest.raises(ValidationError, match="同一明细序号只能指定一次"):
        OfficeRevisionInput.model_validate({
            "request_id": uuid4(),
            "edits": [
                {"sequence": 1, "quantity": "3"},
                {"sequence": 1, "quantity": "4"},
            ],
        })


async def test_office_pilot_department_is_from_the_original_request(db_session):
    before = await rejected_office_request(db_session)
    request = OfficeRevisionCommit(request_id=before.id, basis="a" * 64)
    assert await office_revision_pilot_department(
        db_session, request,
    ) == before.request_department
    missing = request.model_copy(update={"request_id": uuid4()})
    assert await office_revision_pilot_department(db_session, missing) is None


async def test_office_revision_rejects_amount_too_large_to_store(db_session):
    before = await rejected_office_request(db_session)
    await update_purchase_request(db_session, before.id, PurchaseRequestUpdate(items=[
        PurchaseRequestItemInput(
            product_name="打印纸", quantity=Decimal("2"),
            unit_price=Decimal("1000000000"),
        ),
    ]))
    data = OfficeRevisionInput.model_validate({
        "request_id": before.id, "edits": [{"sequence": 1, "quantity": "10000000000"}],
    })
    with pytest.raises(ProcurementOperationError, match="金额超出允许范围") as error:
        await review_office_revision(db_session, data)
    assert error.value.status == 422
