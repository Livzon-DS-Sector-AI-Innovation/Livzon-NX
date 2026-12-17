from contextlib import asynccontextmanager
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from dazah_agent_runtime.workflow import ProposedWrite
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.config import get_settings
from app.modules.agent import api, worker
from app.modules.agent.inbox_reminders import (
    OFFICE_PURCHASE,
    OPERATIONS,
    TRAINING,
    reminder_page,
)
from app.modules.agent.models import AgentWritePilotGrant
from app.modules.agent.runtime_business import prepare_business_write
from app.modules.agent.runtime_models import AgentInboxItem
from app.modules.agent.runtime_store import (
    DecisionIn,
    create_run,
    current_interaction,
    execution_metrics,
    pause,
    submit_decision,
)
from app.modules.agent.schemas import AgentChatRequest
from app.modules.agent.service import AgentService
from app.modules.hr.models import (
    AnnualTrainingPlan,
    AnnualTrainingPlanItem,
    PlanTrackingRecord,
)
from app.modules.procurement.schemas import (
    PurchaseApprovalRequest,
    PurchaseApprovalResult,
    PurchaseRequestCategory,
    PurchaseRequestCreate,
    PurchaseRequestItemInput,
    PurchaseRequestStatus,
)
from app.modules.procurement.service import (
    create_purchase_request,
    get_purchase_approval_workflow,
    get_purchase_request,
    reject_purchase_request,
    submit_purchase_request,
)
from app.platform.identity.data_scope import current_page_actor
from app.platform.identity.models import Department, User


async def test_assistant_inbox_endpoints_are_retired():
    app = FastAPI()
    app.include_router(api.router, prefix="/api/v1/agent")
    path = "/api/v1/agent/inbox"
    item_path = f"{path}/{uuid4()}"
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        for url in (path, item_path):
            assert (await client.get(url)).status_code == 404
        for action in ("read", "start", "complete"):
            assert (await client.post(f"{item_path}/{action}")).status_code == 404


@pytest.mark.parametrize("operation", [TRAINING, OFFICE_PURCHASE])
@pytest.mark.parametrize("revoked", [False, True])
async def test_existing_reminder_and_confirmation_share_the_real_transaction(
    db_session,
    monkeypatch,
    operation,
    revoked,
):
    owner = User(name="试点经办人", role="admin", tenant_key=uuid4().hex)
    department = Department(name=uuid4().hex, feishu_department_id=uuid4().hex)
    db_session.add_all([owner, department])
    await db_session.flush()
    grant = AgentWritePilotGrant(
        tenant_id=owner.tenant_key,
        user_id=owner.id,
        department_id=department.id,
        operation=operation,
    )
    db_session.add(grant)

    if operation == TRAINING:
        plan = AnnualTrainingPlan(
            year=2026, department=department.name, plan_level="部门级"
        )
        db_session.add(plan)
        await db_session.flush()
        plan_item = AnnualTrainingPlanItem(
            plan_id=plan.id,
            month="12月",
            content_and_textbook="需要补录的培训",
        )
        db_session.add(plan_item)
        await db_session.flush()
        arguments = {"year": 2026, "month": 12, "department": department.name}
        source_key = f"{department.id}:2026:12"
        source = {"year": 2026, "month": 12, "record_id": str(plan.id)}
    else:
        token = current_page_actor.set(owner)
        try:
            original = await create_purchase_request(
                db_session,
                PurchaseRequestCreate(
                    category=PurchaseRequestCategory.office,
                    request_department=department.name,
                    request_date=date(2026, 12, 8),
                    items=[
                        PurchaseRequestItemInput(
                            product_name="打印纸",
                            unit="包",
                            quantity=Decimal("2"),
                            unit_price=Decimal("5"),
                        )
                    ],
                ),
            )
        finally:
            current_page_actor.reset(token)
        submitted = await submit_purchase_request(db_session, original.id)
        rejected = await reject_purchase_request(
            db_session,
            original.id,
            PurchaseApprovalRequest(
                approval_role=get_purchase_approval_workflow(original.category)[0],
                result=PurchaseApprovalResult.rejected,
                approver_name="审批人",
                opinion="原单数量需要核对",
                expected_status_updated_at=submitted.status_updated_at,
            ),
        )
        arguments = {
            "request_id": str(rejected.id), "edits": [{"sequence": 1, "quantity": "3"}],
        }
        assert rejected.status_updated_at is not None
        rejected_at = rejected.status_updated_at.isoformat()
        source_key = f"{rejected.id}:{rejected_at}"
        source = {"record_id": str(rejected.id), "rejected_at": rejected_at}

    llm = AsyncMock(
        side_effect=AssertionError("The deterministic flow must not use a model")
    )
    monkeypatch.setattr(worker, "llm_client", SimpleNamespace(chat_json=llm))
    run = await create_run(
        db_session, request=AgentChatRequest(message="核对业务记录"),
        user=owner, key=str(uuid4()), impersonated=False,
    )
    page_key = await reminder_page(db_session, owner, operation, department.name)
    preview, confirmation = await prepare_business_write(
        db_session, AgentService(get_settings()), run, owner,
        ProposedWrite(operation=operation, page_key=page_key, arguments=arguments),
    )
    assert confirmation is not None
    await pause(
        db_session, run, "business_write", preview, expires_at=confirmation.expires_at
    )
    run.version += 1
    await db_session.flush()
    # Normal runs no longer create inbox rows. Simulate an outstanding legacy item.
    assert await db_session.scalar(
        select(AgentInboxItem.id).where(AgentInboxItem.user_id == owner.id)
    ) is None
    db_session.add(AgentInboxItem(
        tenant_id=owner.tenant_key, user_id=owner.id,
        kind=OPERATIONS[operation], source_key=source_key, state="open",
        source={
            **source, "run_id": str(run.id), "grant_id": str(grant.id),
            "grant_version": owner.grant_version, "department": department.name,
            "page_key": page_key,
        },
    ))
    await db_session.flush()
    if operation == TRAINING:
        rows = select(PlanTrackingRecord).where(
            PlanTrackingRecord.plan_item_id == plan_item.id
        )
        assert await db_session.scalar(rows) is None
    else:
        assert await get_purchase_request(db_session, rejected.id) == rejected

    interaction = await current_interaction(db_session, run)
    decision = DecisionIn(
        revision=interaction.revision,
        choice="confirm",
        payload_hash=interaction.payload["payload_hash"],
    )
    for _ in range(2):
        await submit_decision(
            db_session,
            run,
            interaction.id,
            decision,
            "same-user-decision",
            actor_id=owner.id,
        )
    await db_session.flush()
    run.status = "running"
    run.fence = 2
    run.lease_until = worker.utcnow() + worker.LEASE
    await db_session.flush()

    interrupt_commit = not revoked

    class WorkSession:
        @asynccontextmanager
        async def begin(self):
            nonlocal interrupt_commit
            async with db_session.begin_nested():
                yield
                if interrupt_commit and run.status == "completed":
                    interrupt_commit = False
                    raise ConnectionError("simulated-worker-interruption")

        def __getattr__(self, name):
            return getattr(db_session, name)

    @asynccontextmanager
    async def worker_session():
        yield WorkSession()

    monkeypatch.setattr(worker, "async_session_factory", worker_session)
    if revoked:
        grant.is_deleted = True
        await db_session.flush()
        await worker.Work(run.id, run.fence).run()
        assert run.status == "failed" and run.fault_code == "business_write_denied"
        if operation == TRAINING:
            assert await db_session.scalar(rows) is None
        else:
            assert await get_purchase_request(db_session, rejected.id) == rejected
        llm.assert_not_awaited()
        return
    with pytest.raises(ConnectionError, match="simulated-worker-interruption"):
        await worker.Work(run.id, run.fence).invoke()
    await db_session.refresh(run)
    assert run.status == "running"
    if operation == TRAINING:
        assert await db_session.scalar(rows) is None
    else:
        assert await get_purchase_request(db_session, rejected.id) == rejected
    old_fence = run.fence
    run.fence += 1
    await db_session.flush()
    await worker.Work(run.id, run.fence).invoke()
    with pytest.raises(worker.LeaseLostError):
        await worker.Work(run.id, old_fence).invoke()
    await db_session.flush()
    assert run.status == "completed"
    assert run.result["business"]["operation"] == operation
    if operation == TRAINING:
        records = list(await db_session.scalars(rows))
        assert len(records) == 1 and records[0].is_completed is None
        assert run.result["business"]["plan_id"] == str(plan.id)
    else:
        final = await get_purchase_request(db_session, rejected.id)
        assert final.status == PurchaseRequestStatus.rejected
        assert final.approvals == rejected.approvals and final.total_amount == 15
        assert run.result["business"]["record_id"] == str(rejected.id)
    metrics = await execution_metrics(db_session, owner.tenant_key)
    assert metrics["completion_pct"] == 100
    assert metrics["duplicate_successful_writes"] == 0
    llm.assert_not_awaited()
