from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from dazah_agent_runtime.workflow import ProposedWrite
from fastapi import HTTPException
from sqlalchemy import select

from app.core.config import get_settings
from app.modules.agent.access_scope import AgentAccessScopeService
from app.modules.agent.models import AgentWritePilotGrant
from app.modules.agent.runtime_business import (
    checked_business_write,
    prepare_business_write,
)
from app.modules.agent.runtime_models import RuntimeInteraction
from app.modules.agent.runtime_store import (
    DecisionIn,
    create_run,
    submit_decision,
    utcnow,
)
from app.modules.agent.schemas import AgentChatRequest
from app.modules.agent.service import AgentService
from app.modules.hr.models import (
    AnnualTrainingPlan,
    AnnualTrainingPlanItem,
    PlanTrackingRecord,
    TrainingSession,
)
from app.modules.hr.plan_tracking_service import (
    PlanTrackingService,
    TrainingTrackingBackfill,
    TrainingTrackingPeriod,
)
from app.platform.identity.models import Department, User


@pytest.mark.parametrize("legacy_first", [False, True])
async def test_monthly_review_and_backfill_use_the_same_period(
    db_session, legacy_first
):
    department = f"培训测试-{uuid4().hex[:8]}"
    plan = AnnualTrainingPlan(year=2062, department=department, plan_level="部门级")
    db_session.add(plan)
    await db_session.flush()
    pending = AnnualTrainingPlanItem(
        plan_id=plan.id, month="10月", content_and_textbook="缺项"
    )
    tracked = AnnualTrainingPlanItem(
        plan_id=plan.id, month="10", content_and_textbook="已跟踪"
    )
    other_month = AnnualTrainingPlanItem(
        plan_id=plan.id, month="11", content_and_textbook="下月"
    )
    db_session.add_all([pending, tracked, other_month])
    await db_session.flush()
    existing = PlanTrackingRecord(
        plan_id=plan.id,
        plan_item_id=tracked.id,
        department=department,
        year=2062,
        month="10",
        plan_level="部门级",
        is_completed=False,
        actual_time="人工核对记录",
    )
    db_session.add_all([
        existing,
        TrainingSession(plan_item_id=pending.id, training_date=date(2062, 10, 12)),
    ])
    await db_session.flush()
    period = TrainingTrackingPeriod(department=department, year=2062, month=10)
    service = PlanTrackingService(db_session)
    review = await service.review_department_period(period)
    assert {item.title: item.status for item in review.findings} == {
        "缺项": "缺跟踪记录",
        "已跟踪": "未完成",
    }
    rows = await service.repo.list_by_period(2062, 10, "部门级", department)
    assert rows == [existing]
    request = TrainingTrackingBackfill(**period.model_dump(), basis=review.basis())
    if legacy_first:
        await service.sync_period(2062, 10, "部门级", department)
    else:
        ids = await service.backfill_department_period(request)
        assert len(ids) == 1
        await service.sync_period(2062, 10, "部门级", department)
    with pytest.raises(HTTPException) as exc:
        await service.backfill_department_period(request)
    assert exc.value.status_code == 409
    added = (
        await db_session.scalars(
            select(PlanTrackingRecord).where(
                PlanTrackingRecord.plan_item_id == pending.id
            )
        )
    ).all()
    assert len(added) == 1 and added[0].is_completed is None
    assert added[0].actual_time == "10月12日"
    assert existing.actual_time == "人工核对记录"
    assert existing.is_completed is False


async def test_monthly_runtime_links_real_review_to_confirmed_write(
    db_session, monkeypatch
):
    read, write = "hr.review_monthly_training", "hr.backfill_monthly_training"
    monkeypatch.setattr(
        AgentAccessScopeService,
        "get_current_scope",
        AsyncMock(return_value=SimpleNamespace(tool_names=[read, write])),
    )
    user = User(name="培训核对测试", role="admin")
    department = f"培训测试-{uuid4().hex[:8]}"
    organization = Department(name=department, feishu_department_id=uuid4().hex)
    plan = AnnualTrainingPlan(year=2062, department=department, plan_level="部门级")
    db_session.add_all([user, plan, organization])
    await db_session.flush()
    item = AnnualTrainingPlanItem(
        plan_id=plan.id, month="10", content_and_textbook="明确的缺项"
    )
    db_session.add(item)
    await db_session.flush()
    run = await create_run(
        db_session,
        request=AgentChatRequest(message="确认后补录月度培训跟踪"),
        user=user,
        key="training-trial",
        impersonated=False,
    )
    service = AgentService(get_settings())
    proposal = ProposedWrite(
        operation=write,
        page_key="hr:training:plan-tracking",
        arguments={"year": 2062, "month": 10, "department": department},
    )
    with pytest.raises(HTTPException) as missing_grant:
        await prepare_business_write(db_session, service, run, user, proposal)
    assert missing_grant.value.status_code == 403
    grant = AgentWritePilotGrant(
        tenant_id="default", user_id=user.id, operation=write,
        department_id=organization.id,
    )
    db_session.add(grant)
    await db_session.flush()
    preview, prepared = await prepare_business_write(
        db_session, service, run, user, proposal
    )
    assert prepared is not None
    assert preview["plan_id"] == str(plan.id)
    assert "缺跟踪记录 1 项" in str(preview["summary"])
    assert "明确的缺项" in str(preview["arguments"])
    assert (
        await db_session.scalar(
            select(PlanTrackingRecord).where(PlanTrackingRecord.plan_item_id == item.id)
        )
        is None
    )
    interaction = RuntimeInteraction(
        run_id=run.id,
        kind="business_write",
        revision=1,
        payload=preview,
        expires_at=utcnow() + timedelta(minutes=2),
    )
    db_session.add(interaction)
    run.status = "waiting_confirmation"
    await db_session.flush()
    decision = DecisionIn.model_validate(
        {
            "revision": 1,
            "choice": "confirm",
            "payload_hash": preview["payload_hash"],
        }
    )
    for _ in range(2):
        await submit_decision(
            db_session,
            run,
            interaction.id,
            decision,
            "same-confirmation",
            actor_id=user.id,
        )
    saved, request, _ = await checked_business_write(
        db_session, service, run, interaction, user
    )
    assert saved.id == prepared.id
    result = await service.tool_executor.execute_confirmed(
        db_session,
        request=request,
        current_user=user,
        confirmation=saved,
    )
    rows = (
        await db_session.scalars(
            select(PlanTrackingRecord).where(PlanTrackingRecord.plan_item_id == item.id)
        )
    ).all()
    assert result.ok and result.data == {"record_ids": [str(row.id) for row in rows]}
    assert len(rows) == 1 and rows[0].is_completed is None
