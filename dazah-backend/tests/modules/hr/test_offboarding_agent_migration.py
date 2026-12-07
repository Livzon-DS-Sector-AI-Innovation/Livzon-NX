from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from dazah_agent_runtime.workflow import ProposedWrite, RecoverableAgentError
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy import select

from app.core.config import get_settings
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
from app.modules.hr import agent_tools, ai_agent_service
from app.modules.hr.feishu.client import FeishuClient
from app.modules.hr.models import Employee, OffboardingRecord
from app.platform.audit.models import AuditLog
from app.platform.identity.models import Department, User
from app.platform.identity.page_policy import api_binding_for_route
from tests.modules.hr.test_employee_page_permissions import (
    _app,
    _grant,
    _publish_fixture,
)

CREATE_OFFBOARDING = "hr.create_offboarding_record"
OFFBOARDING_PAGE = "hr:offboarding"


@pytest.mark.asyncio
async def test_training_chat_does_not_expose_or_execute_offboarding_tools(monkeypatch):
    route = "/api/v1/hr/ai/chat/stream"
    binding = api_binding_for_route("POST", route)
    assert binding and len(binding.page_keys) == 1
    page_key = binding.page_keys[0]
    assert page_key != "hr:offboarding"
    actor = SimpleNamespace(id=uuid4(), role="user")
    db = SimpleNamespace(execute=AsyncMock())
    grant = _grant(["training-department"]).model_copy(update={"page_key": page_key})
    _publish_fixture(monkeypatch, grant)
    obsolete_names = ("hr_query_offboarding", "hr_create_offboarding_record")
    chat = AsyncMock(
        side_effect=[
            {
                "tool_calls": [
                    {
                        "id": f"removed-{index}",
                        "type": "function",
                        "function": {"name": name, "arguments": "{}"},
                    }
                    for index, name in enumerate(obsolete_names)
                ]
            },
            {"content": "已结束"},
        ]
    )

    async def stream(_messages, **_kwargs):
        yield {"type": "content", "text": "已结束"}

    monkeypatch.setattr(
        ai_agent_service,
        "llm_client",
        SimpleNamespace(chat_with_tools=chat, stream_chat=stream),
    )
    monkeypatch.setattr(
        "app.core.llm.config.get_config",
        AsyncMock(
            return_value=SimpleNamespace(
                enable_thinking=False,
                custom_context=None,
                context_window_tokens=10000,
                compress_threshold=0.8,
                stream_output=True,
            )
        ),
    )
    async with AsyncClient(
        transport=ASGITransport(app=_app(db, actor, None)),
        base_url="http://test",
        headers={"X-Dazah-Page-Key": page_key},
    ) as client:
        response = await client.post(
            route,
            json={
                "messages": [{"role": "user", "content": "确认"}],
                "page_context": {"page": "offboarding"},
            },
        )
    assert response.status_code == 200
    assert '"done": true' in response.text
    assert chat.await_count == 2
    offered = {item["function"]["name"] for item in chat.await_args.kwargs["tools"]}
    assert offered.isdisjoint(obsolete_names)
    messages = chat.await_args.args[0]
    tool_messages = [
        message["content"] for message in messages if message["role"] == "tool"
    ]
    assert len(tool_messages) == 2
    assert all("未知工具" in item for item in tool_messages)
    db.execute.assert_not_awaited()


def test_offboarding_writer_is_a_confirmed_runtime_operation():
    spec = write_tool(CREATE_OFFBOARDING)
    assert spec is not None
    assert spec.name == CREATE_OFFBOARDING
    assert spec.page_keys == (OFFBOARDING_PAGE,)
    assert spec.confirmation_required and not spec.workflow_allowed
    assert spec.runtime_write == "transaction"
    arguments = {
        "employee_id": str(uuid4()),
        "offboarding_date": "2026-12-01",
        "offboarding_type": "辞职",
        "reason": "个人原因",
    }
    assert spec.input_model.model_validate(arguments)
    with pytest.raises(ValidationError):
        spec.input_model.model_validate({**arguments, "status": "离职"})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "after_prepare", ["unchanged", "employee_moved", "page_revoked"]
)
async def test_offboarding_runtime_confirmation_rechecks_scope_and_queues_draft(
    db_session,
    monkeypatch,
    after_prepare,
):
    suffix = uuid4().hex[:8]
    department = Department(
        feishu_department_id=f"leave-agent-{suffix}", name=f"人事测试部门-{suffix}"
    )
    actor = User(name="离职工具经办", role="user", status="active")
    employee = Employee(
        name="测试员工",
        employee_number=f"leave-{suffix}",
        department=department.name,
        position="操作员",
        status="在职",
        hire_date=date(2026, 1, 1),
        feishu_open_id="ou_draft_fixture",
    )
    db_session.add_all([department, actor, employee])
    await db_session.flush()
    grant = _grant([department.feishu_department_id]).model_copy(
        update={"page_key": OFFBOARDING_PAGE}
    )
    _publish_fixture(monkeypatch, grant)
    monkeypatch.setattr(
        AgentAccessScopeService,
        "get_current_scope",
        AsyncMock(return_value=SimpleNamespace(tool_names=[CREATE_OFFBOARDING])),
    )
    feishu = AsyncMock()
    monkeypatch.setattr(FeishuClient, "request", feishu)
    service = AgentService(get_settings())
    run = await create_run(
        db_session,
        request=AgentChatRequest(message="登记测试离职待办"),
        user=actor,
        key=f"confirm-{suffix}",
        impersonated=False,
    )
    arguments = {
        "employee_id": str(employee.id),
        "offboarding_date": "2026-12-01",
        "offboarding_type": "辞职",
        "reason": "个人原因",
    }
    proposal = ProposedWrite(
        operation=CREATE_OFFBOARDING,
        page_key=OFFBOARDING_PAGE,
        arguments=arguments,
    )
    query = select(OffboardingRecord).where(
        OffboardingRecord.employee_id == employee.id
    )
    with pytest.raises(HTTPException) as direct:
        await agent_tools.create_offboarding_record(
            SimpleNamespace(confirmation_id=None),
            agent_tools.OffboardingDraftInput.model_validate(arguments),
        )
    assert direct.value.status_code == 403
    payload, prepared = await prepare_business_write(
        db_session,
        service,
        run,
        actor,
        proposal,
    )
    assert prepared is not None
    assert payload["arguments"] == arguments
    assert await db_session.scalar(query) is None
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
        await checked_business_write(db_session, service, run, interaction, actor)
    await submit_decision(
        db_session,
        run,
        interaction.id,
        DecisionIn(revision=1, choice="confirm", payload_hash=payload["payload_hash"]),
        "offboarding-confirm",
        actor_id=actor.id,
    )
    checked, request, _ = await checked_business_write(
        db_session,
        service,
        run,
        interaction,
        actor,
    )
    assert checked.id == prepared.id
    if after_prepare == "employee_moved":
        employee.sub_department = f"其他部门-{suffix}"
        await db_session.flush()
    elif after_prepare == "page_revoked":
        grant.permissions = ["access", "query"]

    if after_prepare == "unchanged":
        result = await service.tool_executor.execute_confirmed(
            db_session,
            request=request,
            current_user=actor,
            confirmation=checked,
            agent_service=service,
        )
        assert result.ok
        resolved = await service.repo.execute_confirmation(
            db_session,
            checked,
            result_payload=result.model_dump(mode="json"),
            user_id=actor.id,
        )
        assert resolved.status == "executed"
        row = await db_session.scalar(query)
        assert row is not None and row.id == UUID(result.data["id"])
        assert row.status == result.data["status"] == "在职"
        assert row.offboarding_date == date(2026, 12, 1)
        assert row.offboarding_type == "辞职" and row.reason == "个人原因"
        assert row.feishu_write_pending and row.materials_delivery_pending
        assert not row.materials_sent
        audit = await db_session.scalar(
            select(AuditLog).where(
                AuditLog.action == "agent_tool_confirm",
                AuditLog.request_id == str(run.id),
            )
        )
        assert audit is not None and audit.user_id == actor.id
        assert audit.extra["confirmation_id"] == str(checked.id)
        with pytest.raises(
            RecoverableAgentError, match="business_confirmation_invalid",
        ):
            await checked_business_write(db_session, service, run, interaction, actor)
    else:
        with pytest.raises(HTTPException) as denied:
            await service.tool_executor.execute_confirmed(
                db_session,
                request=request,
                current_user=actor,
                confirmation=checked,
                agent_service=service,
            )
        assert denied.value.status_code == 403
        assert await db_session.scalar(query) is None

    assert employee.status == "在职" and not employee.is_deleted
    feishu.assert_not_awaited()
