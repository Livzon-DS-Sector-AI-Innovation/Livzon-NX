from contextlib import asynccontextmanager
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from dazah_agent_runtime.workflow import ProposedWrite, RecoverableAgentError
from fastapi import HTTPException
from sqlalchemy import select

from app.core.config import get_settings
from app.modules.agent import worker
from app.modules.agent.access_scope import AgentAccessScopeService
from app.modules.agent.runtime_business import (
    checked_business_write,
    prepare_business_write,
    write_tool,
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
