import asyncio
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, func, select

from app.modules.agent.models import AgentDomainEvent
from app.modules.procurement import replenishment
from app.modules.procurement.models import PurchaseRequest, PurchaseRequestItem
from app.modules.procurement.replenishment import (
    BasisInput,
    ReplenishmentCommit,
    commit_replenishment,
    read_basis,
)
from app.modules.procurement.schemas import (
    PurchaseApprovalRequest,
    PurchaseApprovalResult,
    PurchaseApprovalRole,
)
from app.modules.procurement.service import (
    approve_purchase_request,
    get_purchase_approval_workflow,
    reject_purchase_request,
)


async def _test_commit_input(db):
    material_code = f"test-{uuid4().hex}"
    department = "测试申购部门"
    basis = await read_basis(
        db, BasisInput(material_code=material_code, department=department)
    )
    return ReplenishmentCommit(
        material_code=material_code,
        material_name="测试物料",
        department=department,
        unit="kg",
        quantity=Decimal("2"),
        unit_price=Decimal("10"),
        open_requested=Decimal(0),
        purchase_basis=basis["version"],
        strategy="conservative",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("decision", ["approved", "rejected"])
async def test_purchase_replay_keeps_one_application_and_outbox(db_session, decision):
    action_id = uuid4()
    data = await _test_commit_input(db_session)
    created = await commit_replenishment(
        db_session, data, action_id=action_id, trace_id=uuid4()
    )
    assert created.id == action_id
    assert created.status == "pending_department_head"
    repeated = await commit_replenishment(
        db_session, data, action_id=action_id, trace_id=uuid4()
    )
    assert repeated.id == created.id
    with pytest.raises(HTTPException) as conflict:
        await commit_replenishment(
            db_session, data, action_id=uuid4(), trace_id=uuid4()
        )
    assert conflict.value.status_code == 409
    assert (
        await db_session.scalar(
            select(func.count())
            .select_from(PurchaseRequest)
            .where(PurchaseRequest.id == action_id)
        )
        == 1
    )
    assert (
        await db_session.scalar(
            select(func.count())
            .select_from(AgentDomainEvent)
            .where(
                AgentDomainEvent.idempotency_key
                == f"procurement.replenishment:{action_id}"
            )
        )
        == 1
    )
    if decision == "rejected":
        reviewed = await reject_purchase_request(
            db_session,
            created.id,
            PurchaseApprovalRequest(
                approval_role=PurchaseApprovalRole.department_head,
                approver_name="人工测试审批人",
                result=PurchaseApprovalResult.rejected,
                opinion="测试驳回",
                expected_status_updated_at=created.status_updated_at,
            ),
        )
    else:
        reviewed = created
        for role in get_purchase_approval_workflow(created.category):
            reviewed = await approve_purchase_request(
                db_session,
                created.id,
                PurchaseApprovalRequest(
                    approval_role=role,
                    approver_name="人工测试审批人",
                    result=PurchaseApprovalResult.approved,
                    expected_status_updated_at=reviewed.status_updated_at,
                ),
            )
    assert reviewed.status == decision


@pytest.mark.asyncio
async def test_purchase_basis_drift_requires_new_confirmation(db_session):
    action_id = uuid4()
    data = await _test_commit_input(db_session)
    created = await commit_replenishment(
        db_session, data, action_id=action_id, trace_id=uuid4()
    )
    previous = await read_basis(db_session, data)
    await approve_purchase_request(
        db_session,
        action_id,
        PurchaseApprovalRequest(
            approval_role=PurchaseApprovalRole.department_head,
            approver_name="人工测试审批人",
            result=PurchaseApprovalResult.approved,
            expected_status_updated_at=created.status_updated_at,
        ),
    )
    current = await read_basis(db_session, data)
    assert previous["lines"][0]["quantity"] == current["lines"][0]["quantity"]
    assert previous["version"] != current["version"]
    stale = data.model_copy(
        update={"open_requested": data.quantity, "purchase_basis": previous["version"]}
    )
    with pytest.raises(HTTPException) as conflict:
        await commit_replenishment(
            db_session, stale, action_id=uuid4(), trace_id=uuid4()
        )
    assert conflict.value.status_code == 409


@pytest.mark.asyncio
async def test_purchase_timeout_rolls_back_application_and_outbox(
    db_session, monkeypatch
):
    action_id = uuid4()
    data = await _test_commit_input(db_session)
    original_publish = replenishment.publish_domain_event

    async def publish_with_timeout(*args, **kwargs):
        await original_publish(*args, **kwargs)
        raise TimeoutError

    with monkeypatch.context() as patch:
        patch.setattr(replenishment, "publish_domain_event", publish_with_timeout)
        with pytest.raises(TimeoutError):
            async with db_session.begin_nested():
                await commit_replenishment(
                    db_session, data, action_id=action_id, trace_id=uuid4()
                )

    assert await db_session.get(PurchaseRequest, action_id) is None
    assert await db_session.scalar(
        select(AgentDomainEvent.id).where(
            AgentDomainEvent.idempotency_key == f"procurement.replenishment:{action_id}"
        )
    ) is None
    retry = await commit_replenishment(
        db_session, data, action_id=action_id, trace_id=uuid4()
    )
    assert retry.id == action_id


@pytest.mark.asyncio
async def test_concurrent_purchases_with_same_basis_serialize(mirror_session_factory):
    first_id, second_id = uuid4(), uuid4()

    async def concurrent_submit(data):
        async with mirror_session_factory.begin() as second:
            await commit_replenishment(
                second, data, action_id=second_id, trace_id=uuid4()
            )

    try:
        async with mirror_session_factory() as first:
            data = await _test_commit_input(first)
            await commit_replenishment(
                first, data, action_id=first_id, trace_id=uuid4()
            )
            contender = asyncio.create_task(concurrent_submit(data))
            try:
                await asyncio.wait({contender}, timeout=0.1)
                assert not contender.done()
                await first.commit()
                with pytest.raises(HTTPException) as conflict:
                    await asyncio.wait_for(contender, timeout=5)
                assert conflict.value.status_code == 409
            finally:
                if not contender.done():
                    contender.cancel()
                    await asyncio.gather(contender, return_exceptions=True)

        async with mirror_session_factory() as check:
            assert await check.get(PurchaseRequest, first_id) is not None
            assert await check.get(PurchaseRequest, second_id) is None
            recovered = await commit_replenishment(
                check, data, action_id=first_id, trace_id=uuid4()
            )
            assert recovered.id == first_id
    finally:
        async with mirror_session_factory.begin() as cleanup:
            await cleanup.execute(
                delete(AgentDomainEvent).where(
                    AgentDomainEvent.idempotency_key.in_(
                        f"procurement.replenishment:{item}"
                        for item in (first_id, second_id)
                    )
                )
            )
            await cleanup.execute(
                delete(PurchaseRequestItem).where(
                    PurchaseRequestItem.purchase_request_id.in_(
                        [str(first_id), str(second_id)]
                    )
                )
            )
            await cleanup.execute(
                delete(PurchaseRequest).where(
                    PurchaseRequest.id.in_([first_id, second_id])
                )
            )
