import hashlib
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as _SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException, status
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.main import app
from app.modules.agent import api
from app.modules.agent.models import AgentToolCall
from app.modules.agent.repository import AgentRepository
from app.modules.agent.runtime_store import runtime_limits
from app.platform.identity.deps import get_current_user

SimpleNamespace: Any = _SimpleNamespace


@pytest.mark.anyio
async def test_safe_trace_export_contains_only_metadata_and_valid_digest(
    db_session: AsyncSession,
) -> None:
    trace_id = uuid4()
    admin: Any = SimpleNamespace(id=uuid4(), role="admin")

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
    db_session.add(
        AgentToolCall(
            correlation_id=correlation_id,
            operation="quality.list_deviations",
            status="failed",
            request_payload={},
            error_message="Agent tool is currently disabled",
            created_at=failed_at,
            updated_at=failed_at,
        )
    )
    await db_session.flush()

    admin: Any = SimpleNamespace(id=uuid4(), role="admin", tenant_key="overview-test")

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
            assert failed_response.json()["data"]["latest_error_trace_id"] == str(
                correlation_id
            )

            recovered_at = datetime.now(UTC) - timedelta(minutes=1)
            db_session.add(
                AgentToolCall(
                    correlation_id=uuid4(),
                    operation="quality.list_deviations",
                    status="succeeded",
                    request_payload={},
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
