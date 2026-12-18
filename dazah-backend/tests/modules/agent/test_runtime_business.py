from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from dazah_agent_runtime.workflow import ProposedWrite, RecoverableAgentError
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import get_db
from app.modules.agent import automation_runner, runtime_api, worker
from app.modules.agent.access_scope import AgentAccessScopeService
from app.modules.agent.models import (
    AgentAutomation,
    AgentAutomationGrant,
    AgentAutomationRun,
    AgentAutomationTrigger,
    AgentAutomationVersion,
    AgentConfirmation,
    AgentStepRun,
)
from app.modules.agent.runtime_business import (
    business_hash,
    checked_business_write,
    prepare_business_write,
    write_tool,
)
from app.modules.agent.runtime_models import (
    RuntimeEvent,
    RuntimeInteraction,
    RuntimeRun,
)
from app.modules.agent.runtime_store import (
    DecisionIn,
    create_run,
    current_interaction,
    submit_decision,
    utcnow,
)
from app.modules.agent.schemas import AgentChatRequest
from app.modules.agent.service import AgentService
from app.modules.agent.tool_registration import ensure_agent_tools_registered
from app.modules.agent.tools import tool_registry
from app.modules.hr.models import AnnualTrainingPlan
from app.modules.procurement.models import PurchaseRequest
from app.modules.production.models import ProductionPlan
from app.modules.quality.models.deviations import Deviation
from app.modules.quality.service import quality_deviation
from app.modules.registration.models.knowledge import (
    KnowledgeArticle,
    KnowledgeCategory,
)
from app.platform.identity.deps import require_current_user
from app.platform.identity.models import User


def test_six_providers_opt_in_to_confirmation_and_keep_approvals_human():
    enrolled = [
        spec for spec in tool_registry.list() if write_tool(spec.name) is not None
    ]
    assert {spec.module for spec in enrolled} >= {
        "production",
        "warehouse",
        "procurement",
        "quality",
        "hr",
        "registration",
    }
    assert all(spec.write and spec.confirmation_required for spec in enrolled)
    assert all(not spec.workflow_allowed for spec in enrolled)
    assert write_tool("procurement.approve_purchase_request") is None
    assert write_tool("procurement.submit_replenishment") is None
    assert write_tool("quality.submit_deviation") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("checkpoint", [
    {"page_read_only": True},
    {"page_context": {"route_path": "/warehouse/materials"}},
])
async def test_shared_page_cannot_prepare_or_execute_a_business_write(checkpoint):
    ensure_agent_tools_registered()
    operation = "warehouse.update_page_record_remark"
    assert write_tool(operation) is not None
    db = AsyncMock()
    service = AgentService(get_settings())
    run = RuntimeRun(checkpoint=checkpoint, impersonated=False)
    user = User(id=uuid4(), name="页面只读验收")
    proposal = ProposedWrite(operation=operation, arguments={})
    interaction = RuntimeInteraction(
        decision="confirm", payload={"confirmation_id": str(uuid4())},
    )
    with pytest.raises(RecoverableAgentError, match="business_write_denied"):
        await prepare_business_write(db, service, run, user, proposal)
    with pytest.raises(RecoverableAgentError, match="business_write_denied"):
        await checked_business_write(db, service, run, interaction, user)
    db.get.assert_not_awaited()
    db.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_reclaimed_external_dispatch_cannot_repeat_the_write(monkeypatch):
    run = SimpleNamespace(id=uuid4())
    pending = SimpleNamespace(id=uuid4(), payload={"dispatch_started": True})
    spec = write_tool("warehouse.update_page_record_remark")
    assert spec is not None and spec.runtime_write == "external"

    @asynccontextmanager
    async def transaction():
        yield

    @asynccontextmanager
    async def session():
        yield SimpleNamespace(begin=transaction)

    monkeypatch.setattr(worker, "async_session_factory", session)
    monkeypatch.setattr(worker, "locked_lease", AsyncMock(return_value=run))
    monkeypatch.setattr(worker, "live_user", AsyncMock())
    monkeypatch.setattr(worker, "current_interaction", AsyncMock(return_value=pending))
    monkeypatch.setattr(
        worker,
        "checked_business_write",
        AsyncMock(return_value=(None, None, spec)),
    )
    work = worker.Work(run.id, 2)
    execute = AsyncMock()
    monkeypatch.setattr(work.service.tool_executor, "execute_confirmed", execute)
    with pytest.raises(RecoverableAgentError, match="business_result_unknown"):
        await work.execute_business_write(pending.id)
    execute.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("operation", "page_key", "model", "expected"),
    [
        (
            "procurement.create_purchase_draft",
            "purchasing:request:request-office",
            PurchaseRequest,
            ("status", "draft"),
        ),
        (
            "quality.create_deviation_draft",
            "quality:deviations:deviation-ledger",
            Deviation,
            ("status", "draft"),
        ),
        (
            "hr.create_department_training_plan",
            "hr:training:annual-plan",
            AnnualTrainingPlan,
            ("plan_level", "部门级"),
        ),
        (
            "registration.create_knowledge_draft",
            "registration:knowledge",
            KnowledgeArticle,
            ("is_published", False),
        ),
    ],
)
async def test_confirmed_business_handlers_use_the_real_domain_transactions(
    db_session,
    monkeypatch,
    operation,
    page_key,
    model,
    expected,
):
    monkeypatch.setattr(
        AgentAccessScopeService,
        "get_current_scope",
        AsyncMock(return_value=SimpleNamespace(tool_names=[operation])),
    )
    if operation == "quality.create_deviation_draft":
        monkeypatch.setattr(
            quality_deviation, "_search_deviation_report_record_codes_from_feishu",
            AsyncMock(return_value=[]),
        )
    owner = User(name="Agent demo write owner", role="admin")
    category = KnowledgeCategory(name=f"Agent fixture {uuid4()}")
    db_session.add_all([owner, category])
    await db_session.flush()
    run = await create_run(
        db_session,
        request=AgentChatRequest(message="创建模拟草稿"),
        user=owner,
        key=f"confirmed-{operation}",
        impersonated=False,
    )
    department = f"DEMO-{str(run.id)[:8]}"
    arguments = {
        "procurement.create_purchase_draft": {
            "category": "office",
            "request_department": department,
            "request_date": date.today().isoformat(),
            "items": [{"product_name": "模拟办公物料", "quantity": 1, "unit_price": 1}],
        },
        "quality.create_deviation_draft": {
            "title": department,
            "description": "模拟偏差内容",
            "department": department,
            "affected_items": "模拟样品",
        },
        "hr.create_department_training_plan": {"year": 2026, "department": department},
        "registration.create_knowledge_draft": {
            "category_id": str(category.id),
            "title": department,
            "content": "模拟文章",
        },
    }
    service = AgentService(get_settings())
    proposal = ProposedWrite(
        operation=operation, page_key=page_key, arguments=arguments[operation]
    )
    payload, prepared = await prepare_business_write(
        db_session,
        service,
        run,
        owner,
        proposal,
    )
    interaction = RuntimeInteraction(
        run_id=run.id,
        kind="business_write",
        revision=1,
        payload=payload,
        expires_at=utcnow() + timedelta(minutes=2),
        decision="confirm",
    )
    confirmation, request, _ = await checked_business_write(
        db_session,
        service,
        run,
        interaction,
        owner,
    )
    assert confirmation.id == prepared.id
    result = await service.tool_executor.execute_confirmed(
        db_session,
        request=request,
        current_user=owner,
        confirmation=confirmation,
    )
    row = await db_session.get(model, UUID(result.data["id"]))
    assert row is not None
    assert getattr(row, expected[0]) == expected[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("activation_fails", [False, True])
async def test_personal_reminder_is_created_and_enabled_by_one_confirmation(
    db_session, monkeypatch, activation_fails,
):
    owner = User(name="Reminder confirmation owner", role="user")
    db_session.add(owner)
    await db_session.flush()
    run = await create_run(
        db_session,
        request=AgentChatRequest(message="按这个安排创建提醒"),
        user=owner,
        key="confirmed-personal-reminder",
        impersonated=False,
    )
    operation = "agent.create_scheduled_reminder"
    proposal = ProposedWrite(
        operation=operation,
        arguments={"title": "例行工作检查", "time": "10:00", "repeat": "weekdays"},
    )
    service = AgentService(get_settings())
    read_automations = select(AgentAutomation).where(
        AgentAutomation.owner_user_id == owner.id,
    )
    assert write_tool("agent.create_scheduled_task") is None
    with pytest.raises(RecoverableAgentError, match="business_write_denied"):
        await prepare_business_write(
            db_session, service, run, owner,
            proposal.model_copy(update={"page_key": "production:overview"}),
        )
    with pytest.raises(RecoverableAgentError, match="tool_parameters_invalid"):
        await prepare_business_write(
            db_session, service, run, owner,
            proposal.model_copy(update={"arguments": {"title": "例行工作检查"}}),
        )
    payload, confirmation = await prepare_business_write(
        db_session, service, run, owner, proposal,
    )
    assert confirmation is not None and confirmation.status == "pending"
    assert payload["page_key"] is None
    assert payload["operation_version"] == "2.0"
    assert payload["arguments"] == {
        "title": "例行工作检查", "time": "10:00",
        "repeat": "weekdays", "timezone": "Asia/Shanghai",
    }
    interaction = RuntimeInteraction(
        run_id=run.id, kind="business_write", revision=1, payload=payload,
        expires_at=utcnow() + timedelta(minutes=2), decision=None,
    )
    with pytest.raises(RecoverableAgentError, match="business_write_denied"):
        await checked_business_write(db_session, service, run, interaction, owner)
    assert await db_session.scalar(read_automations) is None
    interaction.decision = "confirm"
    spec = write_tool(operation)
    assert spec is not None
    previous_spec = replace(spec, capability_version="1.0")
    interaction.payload = {
        **payload, "payload_hash": business_hash(confirmation, owner, previous_spec),
    }
    with pytest.raises(RecoverableAgentError, match="business_confirmation_invalid"):
        await checked_business_write(db_session, service, run, interaction, owner)
    interaction.payload = payload
    confirmed, request, _ = await checked_business_write(
        db_session, service, run, interaction, owner,
    )
    if activation_fails:
        async def failed_activation(_service, db, *, user, automation_id):
            assert user.id == owner.id
            assert await db.get(AgentAutomation, automation_id) is not None
            raise HTTPException(409, "测试启用失败")

        monkeypatch.setattr(
            "app.modules.agent.automation_service.AgentAutomationService.confirm_automation",
            failed_activation,
        )
        with pytest.raises(HTTPException, match="测试启用失败"):
            await service.tool_executor.execute_confirmed(
                db_session, request=request, current_user=owner, confirmation=confirmed,
            )
        assert await db_session.scalar(read_automations) is None
        return
    result = await service.tool_executor.execute_confirmed(
        db_session, request=request, current_user=owner, confirmation=confirmed,
    )
    assert result.ok
    reminder = (await db_session.scalars(read_automations)).one()
    assert result.data == {"id": str(reminder.id)}
    assert reminder.name == "例行工作检查"
    assert reminder.status == "enabled"
    assert reminder.scope_type == "mine"
    assert reminder.source_session_id == run.session_id
    version = await db_session.get(AgentAutomationVersion, reminder.active_version_id)
    assert version is not None and version.definition["concurrency_policy"] == "allow"
    trigger = (await db_session.scalars(select(AgentAutomationTrigger).where(
        AgentAutomationTrigger.automation_id == reminder.id,
    ))).one()
    assert trigger.timezone == "Asia/Shanghai"
    assert trigger.schedule == {"kind": "cron", "cron": "0 10 * * 1-5"}
    assert trigger.next_fire_at is not None
    scheduled = trigger.next_fire_at.astimezone(ZoneInfo(trigger.timezone))
    assert scheduled.weekday() < 5 and (scheduled.hour, scheduled.minute) == (10, 0)
    grant = (await db_session.scalars(select(AgentAutomationGrant).where(
        AgentAutomationGrant.automation_id == reminder.id,
    ))).one()
    assert grant.status == "active"
    assert grant.authorization_scope["schedules"] == [
        {"schedule": trigger.schedule, "timezone": trigger.timezone},
    ]

    due_at = trigger.next_fire_at

    class ScheduleClock(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return due_at.replace(tzinfo=None)
            return due_at.astimezone(tz)

    monkeypatch.setattr(automation_runner, "datetime", ScheduleClock)
    runner = automation_runner.AgentAutomationRunner()
    claimed = await runner.claim_due_work(db_session)
    reminder_work, = [item for item in claimed if item.automation_id == reminder.id]
    assert reminder_work.scheduled_for == due_at
    await runner.execute_work(db_session, reminder_work)
    await db_session.flush()
    task = (await db_session.scalars(
        select(AgentStepRun)
        .join(AgentAutomationRun, AgentAutomationRun.id == AgentStepRun.run_id)
        .where(AgentAutomationRun.automation_id == reminder.id)
    )).one()
    assert task.status == "waiting_manual"
    assert task.input_summary["title"] == "例行工作检查"
    assert trigger.next_fire_at is not None and trigger.next_fire_at > due_at
    assert all(
        item.automation_id != reminder.id
        for item in await runner.claim_due_work(db_session)
    )


@pytest.mark.asyncio
async def test_business_confirmation_previews_exact_parameters_and_executes_once(
    db_session, monkeypatch
):
    operation = "production.create_plan"
    grants = SimpleNamespace(tool_names=[operation])
    access = AsyncMock(return_value=grants)
    monkeypatch.setattr(AgentAccessScopeService, "get_current_scope", access)
    user = User(id=uuid4(), name="Runtime write owner", role="admin")
    db_session.add(user)
    await db_session.flush()
    service = AgentService(get_settings())
    run = await create_run(
        db_session,
        request=AgentChatRequest(message="登记模拟生产计划"),
        user=user,
        key="business-draft",
        impersonated=False,
    )
    product = f"fixture-{run.id}"
    proposal = ProposedWrite(
        operation=operation,
        page_key="production:plan:scheduling",
        arguments={
            "workshop": "模拟车间",
            "product_name": product,
            "plan_date": date.today().isoformat(),
        },
    )
    scope = select(ProductionPlan).where(ProductionPlan.product_name == product)
    payload, confirmation = await prepare_business_write(
        db_session,
        service,
        run,
        user,
        proposal,
    )
    assert await db_session.scalar(scope) is None
    assert payload["arguments"] == proposal.arguments
    interaction = RuntimeInteraction(
        run_id=run.id,
        kind="business_write",
        revision=1,
        payload=payload,
        expires_at=utcnow() + timedelta(minutes=2),
    )
    db_session.add(interaction)
    run.status = "waiting_confirmation"
    await db_session.flush()
    with pytest.raises(RecoverableAgentError, match="business_write_denied"):
        await checked_business_write(db_session, service, run, interaction, user)
    with pytest.raises(HTTPException) as tampered:
        await submit_decision(
            db_session,
            run,
            interaction.id,
            DecisionIn(revision=1, choice="confirm", payload_hash="0" * 64),
            "tampered",
            actor_id=user.id,
        )
    assert tampered.value.status_code == 409
    decision = DecisionIn.model_validate(
        {
            "revision": 1,
            "choice": "confirm",
            "payload_hash": payload["payload_hash"],
        }
    )
    for _ in range(2):
        await submit_decision(
            db_session,
            run,
            interaction.id,
            decision,
            "confirm",
            actor_id=user.id,
        )
    saved, request, spec = await checked_business_write(
        db_session,
        service,
        run,
        interaction,
        user,
    )
    assert saved.id == confirmation.id and spec.name == operation
    access.return_value = SimpleNamespace(tool_names=[])
    with pytest.raises(HTTPException) as denied:
        await service.tool_executor.execute_confirmed(
            db_session,
            request=request,
            current_user=user,
            confirmation=confirmation,
        )
    assert denied.value.status_code == 403
    assert await db_session.scalar(scope) is None
    access.return_value = grants
    result = await service.tool_executor.execute_confirmed(
        db_session,
        request=request,
        current_user=user,
        confirmation=confirmation,
    )
    await service.repo.execute_confirmation(
        db_session,
        confirmation,
        result_payload=result.data,
        user_id=user.id,
    )
    with pytest.raises(RecoverableAgentError, match="business_confirmation_invalid"):
        await checked_business_write(db_session, service, run, interaction, user)
    assert [str(plan.id) for plan in (await db_session.scalars(scope)).all()] == [
        result.data["id"],
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ["decision", "cancel", "expired"])
async def test_cancelled_deviation_run_closes_its_pending_confirmation(
    db_session, monkeypatch, entry,
):
    operation = "quality.create_deviation_draft"
    monkeypatch.setattr(AgentAccessScopeService, "get_current_scope", AsyncMock(
        return_value=SimpleNamespace(tool_names=[operation]),
    ))
    owner = User(name="Deviation cancellation owner", role="admin")
    db_session.add(owner)
    await db_session.flush()
    marker = f"DEMO-{uuid4()}"
    run = await create_run(
        db_session, request=AgentChatRequest(message="登记模拟质量偏差草稿"),
        user=owner, key=marker, impersonated=False,
    )
    payload, confirmation = await prepare_business_write(
        db_session, AgentService(get_settings()), run, owner,
        ProposedWrite(
            operation=operation, page_key="quality:deviations:deviation-ledger",
            arguments={
                "deviation_code": marker, "title": marker, "description": "模拟偏差",
                "department": "质量部", "affected_items": "模拟样品",
            },
        ),
    )
    assert confirmation is not None and confirmation.status == "pending"
    unrelated = AgentConfirmation(
        user_id=owner.id, session_id=run.session_id, operation=operation,
        summary="同一会话的其他确认项", expires_at=confirmation.expires_at,
        request_payload={**confirmation.request_payload, "trace_id": str(uuid4())},
    )
    db_session.add(unrelated)
    expires_at = (
        utcnow() - timedelta(seconds=1) if entry == "expired"
        else confirmation.expires_at
    )
    await worker.pause(
        db_session, run, "business_write", payload, expires_at=expires_at,
    )
    interaction = await current_interaction(db_session, run)
    assert interaction is not None
    scope = select(Deviation.id).where(Deviation.deviation_code == marker)
    assert await db_session.scalar(scope) is None

    if entry == "expired":
        @asynccontextmanager
        async def existing_session():
            yield SimpleNamespace(
                begin=db_session.begin_nested, scalars=db_session.scalars,
                add=db_session.add, execute=db_session.execute,
            )

        monkeypatch.setattr(worker, "async_session_factory", existing_session)
        await worker.expire_interactions()
    else:
        async def request_db():
            yield db_session

        app = FastAPI()
        app.include_router(runtime_api.router)
        app.dependency_overrides.update({
            get_db: request_db, require_current_user: lambda: owner,
        })
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test",
        ) as client:
            path = f"/runs/{run.id}"
            if entry == "decision":
                path += f"/interactions/{interaction.id}/decisions"
                answer = {
                    "revision": interaction.revision, "choice": "cancel",
                    "payload_hash": payload["payload_hash"],
                }
            else:
                path += "/cancel"
                answer = None
            for _ in range(2):
                response = await client.post(
                    path, json=answer, headers={"Idempotency-Key": "cancel-draft"},
                )
                assert response.status_code == 200
                assert response.json()["status"] == "cancelled"

    assert run.status == "cancelled"
    await db_session.refresh(confirmation)
    assert confirmation.status == "cancelled" and confirmation.executed_at is None
    await db_session.refresh(unrelated)
    assert unrelated.status == "pending"
    events = list(await db_session.scalars(
        select(RuntimeEvent.kind).where(RuntimeEvent.run_id == run.id)
    ))
    assert events.count("cancelled") == 1 and "business_dispatch" not in events
    assert await db_session.scalar(scope) is None
