from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from dazah_agent_runtime.workflow import ProposedWrite, RecoverableAgentError
from fastapi import HTTPException
from sqlalchemy import select

from app.core.config import get_settings
from app.modules.agent.automation_runner import (
    AgentAutomationRunner,
    AutomationWorkItem,
)
from app.modules.agent.models import AgentAutomation, AgentAutomationTrigger
from app.modules.agent.runtime_business import (
    checked_business_write,
    prepare_business_write,
)
from app.modules.agent.runtime_models import RuntimeInteraction
from app.modules.agent.runtime_store import create_run, utcnow
from app.modules.agent.schemas import AgentChatRequest
from app.modules.agent.service import AgentService
from app.modules.agent.tools import BusinessPreviewChanged
from app.platform.identity.models import User


@pytest.mark.asyncio
async def test_owner_can_pause_edit_and_resume_after_confirming_each_preview(
    db_session,
):
    owner = User(name="提醒编辑者", role="user", tenant_key="local")
    stranger = User(name="其他租户用户", role="user", tenant_key="another-tenant")
    db_session.add_all([owner, stranger])
    await db_session.flush()
    service = AgentService(get_settings())
    title = f"现场检查-{uuid4().hex}"

    async def prepare(user, key, operation, arguments):
        run = await create_run(
            db_session,
            request=AgentChatRequest(message="调整提醒"),
            user=user,
            key=key,
            impersonated=False,
        )
        payload, confirmation = await prepare_business_write(
            db_session,
            service,
            run,
            user,
            ProposedWrite(operation=operation, arguments=arguments),
        )
        return run, payload, confirmation

    async def confirm(prepared):
        run, payload, confirmation = prepared
        assert confirmation is not None
        interaction = RuntimeInteraction(
            run_id=run.id,
            kind="business_write",
            revision=1,
            payload=payload,
            expires_at=utcnow() + timedelta(minutes=2),
            decision="confirm",
        )
        saved, request, _ = await checked_business_write(
            db_session,
            service,
            run,
            interaction,
            owner,
        )
        return await service.tool_executor.execute_confirmed(
            db_session,
            request=request,
            current_user=owner,
            confirmation=saved,
        )

    create = "agent.create_scheduled_reminder"
    change = "agent.change_scheduled_reminder"
    created = await confirm(
        await prepare(
            owner,
            "create-reminder",
            create,
            {
                "title": title,
                "time": "10:00",
                "repeat": "weekdays",
            },
        )
    )
    reminder_id = created.data["id"]
    reminder = await db_session.get(AgentAutomation, UUID(reminder_id))
    assert reminder is not None
    initial_version = reminder.active_version_id
    original_trigger = (
        await db_session.scalars(
            select(AgentAutomationTrigger).where(
                AgentAutomationTrigger.automation_id == reminder.id,
                AgentAutomationTrigger.is_deleted.is_(False),
            )
        )
    ).one()

    _, not_found, pending = await prepare(
        stranger,
        "other-title",
        change,
        {"reminder_title": title, "action": "pause"},
    )
    assert pending is None and "未找到" in not_found["summary"]
    with pytest.raises((RecoverableAgentError, HTTPException)) as denied:
        await prepare(
            stranger,
            "other-id",
            change,
            {
                "automation_id": reminder_id,
                "action": "pause",
            },
        )
    assert getattr(denied.value, "status_code", 404) == 404

    pause = await prepare(
        owner,
        "pause-reminder",
        change,
        {
            "reminder_title": title,
            "action": "pause",
        },
    )
    stale = await prepare(
        owner,
        "stale-change",
        change,
        {
            "automation_id": reminder_id,
            "action": "update",
            "time": "09:00",
        },
    )
    assert pause[1]["arguments"]["事项"] == title
    assert (
        reminder.status == "enabled" and reminder.active_version_id == initial_version
    )
    paused = await confirm(pause)
    assert paused.data["status"] == "paused" and reminder.status == "paused"
    assert reminder.active_version_id == initial_version
    with pytest.raises(BusinessPreviewChanged):
        await confirm(stale)

    edit = await prepare(
        owner,
        "edit-reminder",
        change,
        {
            "automation_id": reminder_id,
            "action": "update",
            "time": "15:30",
            "repeat": "daily",
        },
    )
    assert edit[1]["arguments"]["时间"] == "10:00"
    assert edit[1]["arguments"]["修改后时间"] == "15:30"
    assert reminder.active_version_id == initial_version
    edited = await confirm(edit)
    assert edited.data["status"] == "paused"
    assert edited.data["title"] == title and edited.data["time"] == "15:30"
    assert reminder.active_version_id != initial_version
    resumed = await confirm(
        await prepare(
            owner,
            "resume-reminder",
            change,
            {
                "automation_id": reminder_id,
                "action": "resume",
            },
        )
    )
    assert resumed.data["status"] == "enabled"
    trigger = (
        await db_session.scalars(
            select(AgentAutomationTrigger).where(
                AgentAutomationTrigger.automation_id == reminder.id,
                AgentAutomationTrigger.is_deleted.is_(False),
            )
        )
    ).one()
    assert trigger.schedule == {"kind": "cron", "cron": "30 15 * * *"}
    assert trigger.next_fire_at > utcnow()
    stale_work = AutomationWorkItem(
        kind="trigger",
        automation_id=reminder.id,
        trigger_id=original_trigger.id,
        scheduled_for=original_trigger.next_fire_at,
    )
    assert (
        await AgentAutomationRunner()._create_and_execute_run(db_session, stale_work)
        is None
    )

    await confirm(
        await prepare(
            owner,
            "same-title",
            create,
            {
                "title": title,
                "time": "08:00",
                "repeat": "daily",
            },
        )
    )
    _, ambiguous, pending = await prepare(
        owner,
        "ambiguous-title",
        change,
        {"reminder_title": title, "action": "pause"},
    )
    assert pending is None and "同名" in ambiguous["summary"]
    assert reminder.status == "enabled"
