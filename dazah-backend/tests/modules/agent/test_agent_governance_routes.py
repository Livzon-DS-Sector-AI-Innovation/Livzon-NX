import hashlib
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as _SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException, status
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.main import app
from app.modules.agent import api
from app.modules.agent.models import (
    AgentAutomationRun,
    AgentConfirmation,
    AgentDomainEvent,
    AgentMessage,
    AgentPushDelivery,
    AgentSession,
    AgentToolCall,
)
from app.modules.agent.repository import AgentRepository
from app.modules.agent.runtime_models import RuntimeRun
from app.modules.agent.runtime_store import runtime_limits
from app.platform.audit.models import AuditLog
from app.platform.identity.deps import get_current_user
from app.platform.identity.models import User

SimpleNamespace: Any = _SimpleNamespace


@pytest.mark.anyio
async def test_safe_trace_export_contains_only_metadata_and_valid_digest(
    db_session: AsyncSession,
) -> None:
    trace_id = uuid4()
    admin: Any = SimpleNamespace(id=uuid4(), role="admin", tenant_key="overview-test")

    response = await api.export_control_plane_trace(
        trace_id=trace_id,
        db=db_session,
        current_user=admin,
    )
    payload = json.loads(response.body)

    assert payload["content_policy"] == (
        "metadata_only_no_business_body_or_credentials"
    )
    assert payload["filters"] == {"trace_id": str(trace_id)}
    assert payload["trace"]["timeline"] == []
    canonical = json.dumps(
        payload["trace"],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    assert payload["verification"]["sha256"] == hashlib.sha256(canonical).hexdigest()
    assert response.headers["content-disposition"].endswith(f'{trace_id}.json"')


@pytest.mark.anyio
async def test_runtime_overview_reports_empty_healthy_baseline(
    db_session: AsyncSession,
) -> None:
    response = await api.get_control_plane_runtime_overview(
        db=db_session,
        current_user=SimpleNamespace(
            id=uuid4(), role="admin", tenant_key="overview-test",
        ),
    )
    payload = json.loads(response.body)["data"]

    assert payload == {
        "pending_confirmations": 0,
        "queued_runs": 0,
        "running_runs": 0,
        "web_run_usage": {
            "open_runs": 0,
            "queued": 0,
            "running": 0,
            "recovery_due": 0,
            "waiting_for_user": 0,
            "waiting_approval": 0,
            "failed_last_day": 0,
        },
        "web_run_limits": runtime_limits().model_dump(),
        "execution_metrics": {
            "completion_pct": None,
            "handoff_pct": None,
            "duplicate_successful_writes": 0,
            "failed_tool_calls": 0,
        },
        "failed_deliveries": 0,
        "latest_error_trace_id": None,
        "latest_error_at": None,
    }


@pytest.mark.anyio
async def test_runtime_overview_clears_failure_after_same_tool_recovers(
    db_session: AsyncSession,
) -> None:
    correlation_id = uuid4()
    failed_at = datetime.now(UTC) - timedelta(minutes=2)
    admin = User(name="Trace owner", role="admin", tenant_key=uuid4().hex)
    foreign = User(name="Other tenant admin", role="admin", tenant_key=uuid4().hex)
    db_session.add_all([admin, foreign])
    await db_session.flush()

    def subject(user: User) -> dict[str, Any]:
        return {"subject": {"user_id": str(user.id), "tenant_id": user.tenant_key}}

    db_session.add(
        AgentToolCall(
            correlation_id=correlation_id,
            operation="quality.list_deviations",
            status="failed",
            request_payload=subject(admin),
            error_message="Agent tool is currently disabled",
            created_at=failed_at,
            updated_at=failed_at,
        )
    )
    db_session.add_all([
        AgentToolCall(
            correlation_id=uuid4(), operation="quality.list_deviations",
            status="failed", request_payload=subject(foreign),
            created_at=failed_at + timedelta(seconds=15),
        ),
        AgentToolCall(
            correlation_id=uuid4(), operation="quality.list_deviations",
            status="succeeded", request_payload=subject(foreign),
            created_at=failed_at + timedelta(seconds=30),
        ),
        AgentToolCall(
            correlation_id=uuid4(), operation="quality.list_deviations",
            status="failed",
            request_payload={"subject": {"tenant_id": admin.tenant_key}},
            created_at=failed_at + timedelta(seconds=40),
        ),
    ])
    await db_session.flush()

    async def override_db() -> Any:
        yield db_session

    async def override_current_user() -> Any:
        return admin

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_current_user
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            failed_response = await client.get("/api/v1/agent/control/runtime-overview")
            assert failed_response.status_code == status.HTTP_200_OK
            overview = failed_response.json()["data"]
            assert "inbox_metrics" not in overview
            assert "mean_reminder_seconds" not in overview["execution_metrics"]
            assert failed_response.json()["data"]["latest_error_trace_id"] == str(
                correlation_id
            )

            recovered_at = datetime.now(UTC) - timedelta(minutes=1)
            db_session.add(
                AgentToolCall(
                    correlation_id=uuid4(),
                    operation="quality.list_deviations",
                    status="succeeded",
                    request_payload=subject(admin),
                    created_at=recovered_at,
                    updated_at=recovered_at,
                )
            )
            await db_session.flush()

            recovered_response = await client.get(
                "/api/v1/agent/control/runtime-overview"
            )
            assert recovered_response.status_code == status.HTTP_200_OK
            assert recovered_response.json()["data"]["latest_error_trace_id"] is None
            assert recovered_response.json()["data"]["latest_error_at"] is None
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.anyio
async def test_control_trace_and_delivery_counts_are_tenant_scoped(
    db_session: AsyncSession,
) -> None:
    tenant_a = User(name="Tenant A", role="admin", tenant_key=uuid4().hex)
    tenant_b = User(name="Tenant B", role="admin", tenant_key=uuid4().hex)
    db_session.add_all([tenant_a, tenant_b])
    await db_session.flush()
    shared_trace_id = uuid4()
    tenant_b_trace_id = uuid4()

    sessions = [AgentSession(user_id=actor.id) for actor in (tenant_a, tenant_b)]
    db_session.add_all(sessions)
    await db_session.flush()
    refs: list[AgentToolCall] = []
    for actor, session in zip((tenant_a, tenant_b), sessions, strict=True):
        call = AgentToolCall(
            session_id=session.id, correlation_id=shared_trace_id,
            operation="hr.review_monthly_training", status="succeeded",
            request_payload={},
        )
        refs.append(call)
        db_session.add_all([
            call,
            AgentMessage(
                session_id=session.id, role="user", content="private-test-message",
                message_metadata={"trace_id": str(shared_trace_id)},
            ),
            AgentConfirmation(
                session_id=session.id, user_id=actor.id, operation="hr.backfill",
                summary="private-test-confirmation",
                request_payload={"trace_id": str(shared_trace_id)},
                expires_at=datetime.now(UTC) + timedelta(minutes=5),
            ),
            AgentDomainEvent(
                source_module="hr", event_type="hr.plan.reviewed.v1",
                event_version="v1", subject_type="plan", subject_id=uuid4().hex,
                correlation_id=shared_trace_id,
                idempotency_key=uuid4().hex, created_by=actor.id,
            ),
            AuditLog(
                user_id=actor.id, action="agent.capability.search",
                resource_type="agent_capability_search",
                request_id=str(shared_trace_id),
            ),
        ])
    db_session.add_all([
        AgentToolCall(
            session_id=sessions[0].id, correlation_id=shared_trace_id,
            operation="hr.list_contacts", status="failed",
            request_payload={"subject": {"user_id": str(tenant_b.id)}},
        ),
        AgentDomainEvent(
            source_module="hr", event_type="hr.plan.reviewed.v1", event_version="v1",
            subject_type="plan", subject_id=uuid4().hex, correlation_id=shared_trace_id,
            idempotency_key=uuid4().hex,
        ),
    ])
    foreign_run = RuntimeRun(
        id=tenant_b_trace_id, tenant_id=tenant_b.tenant_key, user_id=tenant_b.id,
        session_id=sessions[1].id, message_id=uuid4(), session_version=0,
        request_key=uuid4().hex, request_hash="b" * 64, status="failed",
    )
    db_session.add_all([
        foreign_run,
        AgentToolCall(
            session_id=sessions[1].id, correlation_id=foreign_run.id,
            operation="hr.list_contacts", status="failed", request_payload={},
        ),
        AgentDomainEvent(
            source_module="hr", event_type="hr.plan.reviewed.v1", event_version="v1",
            subject_type="plan", subject_id=uuid4().hex, correlation_id=foreign_run.id,
            idempotency_key=uuid4().hex,
        ),
    ])
    for actor, run_id in ((tenant_a, shared_trace_id), (tenant_b, uuid4())):
        automation_run = AgentAutomationRun(
            id=run_id, automation_id=uuid4(), owner_user_id=actor.id,
            version_id=uuid4(), correlation_id=uuid4(), idempotency_key=uuid4().hex,
        )
        db_session.add(automation_run)
        for recipient in (tenant_a, tenant_b):
            db_session.add(AgentPushDelivery(
                automation_id=automation_run.automation_id, run_id=run_id,
                template_version_id=uuid4(), recipient_type="user",
                recipient_user_id=recipient.id, template_key="report",
                template_version=1,
                status="failed", idempotency_key=uuid4().hex,
            ))
    await db_session.flush()

    test_app = FastAPI()
    test_app.include_router(api.router)
    viewer = tenant_a

    async def database():
        yield db_session

    async def current_user():
        return viewer

    test_app.dependency_overrides[get_db] = database
    test_app.dependency_overrides[get_current_user] = current_user
    async with AsyncClient(
        transport=ASGITransport(app=test_app), base_url="http://test",
    ) as client:
        response = await client.get("/control/runtime-overview")
        assert response.status_code == 200
        assert response.json()["data"]["latest_error_trace_id"] is None
        assert response.json()["data"]["failed_deliveries"] == 1
        trace = await client.get(f"/control/traces/{shared_trace_id}")
        assert trace.status_code == 200
        assert trace.json()["data"]["counts"] == {
            "tool_calls": 1, "messages": 1, "confirmations": 1, "domain_events": 1,
            "deliveries": 1, "capability_searches": 1, "audit_receipts": 0,
        }
        assert str(refs[0].id) in trace.text
        assert str(refs[1].id) not in trace.text
        assert "private-test-message" not in trace.text
        export = await client.get(f"/control/traces/{shared_trace_id}/export")
        assert export.status_code == 200
        assert export.json()["trace"] == trace.json()["data"]

        denied = await client.get(f"/control/traces/{tenant_b_trace_id}")
        assert denied.status_code == 200
        assert denied.json()["data"]["timeline"] == []
        denied_export = await client.get(f"/control/traces/{tenant_b_trace_id}/export")
        assert denied_export.status_code == 200
        assert denied_export.json()["trace"]["timeline"] == []

        viewer = tenant_b
        own = await client.get(f"/control/traces/{tenant_b_trace_id}")
        assert own.status_code == 200
        assert own.json()["data"]["counts"]["tool_calls"] == 1
        assert own.json()["data"]["counts"]["domain_events"] == 1
        own_overview = await client.get("/control/runtime-overview")
        assert own_overview.json()["data"]["latest_error_trace_id"] == str(
            tenant_b_trace_id,
        )


@pytest.mark.anyio
async def test_runtime_overview_rejects_non_admin(db_session: AsyncSession) -> None:
    with pytest.raises(HTTPException) as exc:
        await api.get_control_plane_runtime_overview(
            db=db_session,
            current_user=SimpleNamespace(id=uuid4(), role="user"),
        )

    assert exc.value.status_code == status.HTTP_403_FORBIDDEN


@pytest.mark.anyio
async def test_confirmation_control_list_persists_expired_status(
    db_session: AsyncSession,
) -> None:
    confirmation = await AgentRepository().create_confirmation(
        db_session,
        session_id=None,
        user_id=None,
        operation="identity.deliver_feishu_message",
        summary="过期投递确认",
        risk_level="medium",
        request_payload={},
        expires_at=datetime.now(UTC) - timedelta(seconds=1),
    )

    response = await api.list_control_plane_confirmations(
        page=1,
        page_size=20,
        status_value=None,
        user_id=None,
        db=db_session,
        current_user=SimpleNamespace(id=uuid4(), role="admin"),
    )
    payload = json.loads(response.body)["data"]

    assert payload["items"][0]["id"] == str(confirmation.id)
    assert payload["items"][0]["status"] == "expired"
