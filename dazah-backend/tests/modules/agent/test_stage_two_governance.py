from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.agent import api
from app.modules.agent.access_scope import AgentAccessScopeService
from app.modules.agent.catalog import ToolCatalogService
from app.modules.agent.models import (
    AgentAutomation,
    AgentAutomationRun,
    AgentMessage,
    AgentRunEvent,
    AgentStepRun,
)
from app.modules.agent.service import AgentService
from app.platform.identity import deps
from app.platform.identity.models import User, UserPageGrant
from app.platform.identity.rbac import seed_menus


@pytest.mark.asyncio
async def test_capabilities_http_tracks_permission_disabled_and_sync_failure(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await seed_menus(db_session)
    user = User(name="能力验收", role="user", tenant_key="local")
    db_session.add(user)
    await db_session.flush()
    grant = UserPageGrant(
        user_id=user.id,
        page_key="purchasing:supplier",
        permissions=["access", "query"],
        scope_type="all",
        sensitive_actions=[],
    )
    db_session.add(grant)
    await db_session.flush()
    app = FastAPI()
    app.include_router(api.router, prefix="/agent")
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[deps.get_current_user] = lambda: user
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/agent/capabilities")
        assert response.status_code == 200
        data = response.json()["data"]
        tools = {tool["operation"]: tool for tool in data["tools"]}
        assert tools["analytics.aggregate"]["state"] == "available"
        assert tools["analytics.aggregate"]["permission_sources"][0]["source"] == "user"
        assert tools["quality.list_deviations"]["state"] == "unauthorized"
        assert "identity.search_personnel" not in tools
        assert any(item["state"] == "not_integrated" for item in data["modules"])
        await ToolCatalogService().set_enabled(
            db_session, operation="analytics.aggregate", enabled=False
        )
        assert (
            next(
                item
                for item in (await client.get("/agent/capabilities")).json()["data"][
                    "tools"
                ]
                if item["operation"] == "analytics.aggregate"
            )["state"]
            == "disabled"
        )
        assert (
            await client.get(f"/agent/control/capabilities/{user.id}")
        ).status_code == 403
        user.role = "admin"
        diagnosis = await client.get(f"/agent/control/capabilities/{user.id}")
        assert diagnosis.status_code == 200
        assert any(
            item["state"] == "not_integrated" and item["reason"]
            for item in diagnosis.json()["data"]["tools"]
        )
        foreign = User(name="跨租户诊断验收", role="user", tenant_key="foreign")
        db_session.add(foreign)
        await db_session.flush()
        assert (
            await client.get(f"/agent/control/capabilities/{foreign.id}")
        ).status_code == 404
        user.role = "user"
        monkeypatch.setattr(
            AgentAccessScopeService,
            "get_current_scope",
            AsyncMock(side_effect=HTTPException(403, "synthetic-secret-error")),
        )
        failed = await client.get("/agent/capabilities")
        assert failed.status_code == 200
        assert failed.json()["data"]["sync_status"] == "failed"
        assert all(
            item["state"] == "sync_failed" for item in failed.json()["data"]["tools"]
        )
        assert "synthetic-secret-error" not in failed.text
        user.status = "disabled"
        assert (await client.get("/agent/capabilities")).status_code == 403




@pytest.mark.asyncio
async def test_run_explanation_http_owns_trace_and_omits_raw_errors(
    db_session: AsyncSession,
) -> None:
    await seed_menus(db_session)
    user = User(name="运行验收", role="user", tenant_key="local")
    other = User(name="其他用户", role="user", tenant_key="local")
    db_session.add_all([user, other])
    await db_session.flush()
    automation = AgentAutomation(owner_user_id=user.id, name="验收", status="enabled")
    db_session.add(automation)
    await db_session.flush()
    run = AgentAutomationRun(
        automation_id=automation.id,
        owner_user_id=user.id,
        version_id=uuid4(),
        correlation_id=uuid4(),
        idempotency_key=uuid4().hex,
        status="failed",
        error_code="automation.execution_failed",
        error_message="password=synthetic-secret",
    )
    db_session.add(run)
    await db_session.flush()
    db_session.add(
        AgentStepRun(
            run_id=run.id,
            step_key="failed",
            attempt=1,
            status="failed",
            operation="procurement.create_purchase_request",
        )
    )
    await db_session.flush()
    db_session.add(
        AgentRunEvent(
            run_id=run.id,
            event_type="run_retry_scheduled",
            actor_type="system",
            payload_summary={"error": "password=synthetic-secret", "retry_count": 1},
        )
    )
    await db_session.flush()
    app = FastAPI()
    app.include_router(api.router, prefix="/agent")
    app.dependency_overrides[get_db] = lambda: db_session
    actor = [user]
    app.dependency_overrides[deps.get_current_user] = lambda: actor[0]
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(f"/agent/automation-runs/{run.id}/explanation")
        assert response.status_code == 200
        assert response.json()["data"]["trace_id"] == str(run.correlation_id)
        assert "人工核对" in response.json()["data"]["recovery"]
        assert "synthetic-secret" not in response.text
        assert response.json()["data"]["facts"][0]["step_key"] == "failed"
        detail = await client.get(f"/agent/automation-runs/{run.id}")
        assert detail.status_code == 200
        assert "synthetic-secret" not in detail.text
        events = await client.get(f"/agent/automation-runs/{run.id}/events")
        assert events.status_code == 200
        assert "synthetic-secret" not in events.text
        actor[0] = other
        assert (
            await client.get(f"/agent/automation-runs/{run.id}/explanation")
        ).status_code == 404


def test_old_grant_history_is_not_model_input() -> None:
    user = User(id=uuid4(), name="上下文验收", grant_version=3)
    legacy = AgentMessage(role="assistant", content="旧业务结果", message_metadata={})
    old = AgentMessage(
        role="assistant", content="撤权前结果", message_metadata={"grant_version": 2}
    )
    current = AgentMessage(
        role="user", content="当前问题", message_metadata={"grant_version": 3}
    )
    assert AgentService._authorized_history([legacy, old, current], user) == [current]
