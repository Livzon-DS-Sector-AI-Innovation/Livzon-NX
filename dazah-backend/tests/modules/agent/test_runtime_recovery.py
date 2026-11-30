from unittest.mock import AsyncMock

import pytest

from app.modules.agent.access_scope import AgentAccessScopeService
from app.modules.agent.runtime_recovery import (
    begin_recovery,
    handoff_details,
    recovery_events,
    verify_recovery,
)
from app.modules.agent.runtime_store import claim, create_run, locked_lease
from app.modules.agent.schemas import AgentChatRequest
from app.platform.identity.models import User


@pytest.mark.asyncio
async def test_recovery_replay_preserves_budget_and_requires_verification(
    db_session, monkeypatch
):
    monkeypatch.setattr(AgentAccessScopeService, "get_current_scope", AsyncMock())
    user = User(name="Recovery owner")
    db_session.add(user)
    await db_session.flush()
    run = await create_run(
        db_session, user=user, request=AgentChatRequest(message="查询"),
        key="recovery-budget", impersonated=False,
    )
    lease = await claim(db_session)
    assert lease is not None and lease[0] == run.id
    run = await locked_lease(db_session, *lease)

    for cycle in range(1, 5):
        occurrence = f"graph:{cycle}"
        for _ in range(2):
            assert await begin_recovery(
                db_session, run, occurrence=occurrence, stage="read",
                code="tool_unavailable", retryable=True,
                previous=f"graph:{cycle - 1}" if cycle > 1 else None,
            ) is (cycle <= 3)
    assert run.status == "recovering"
    details = await handoff_details(db_session, run, "graph:4")
    assert details["automatic_attempts"] == 3
    assert details["budget_exhausted"] is True
    assert details["fault_id"]
    await verify_recovery(db_session, run, "unseen")
    assert run.status == "recovering"
    for _ in range(2):
        await verify_recovery(db_session, run, "graph:4")
    events = await recovery_events(db_session, run)
    assert [e.kind for e in events].count("recovery_verified") == 1
    assert [e.kind for e in events].count("recovery_attempt") == 3
    assert run.status == "running"
    assert run.fault_code is None

    assert not await begin_recovery(
        db_session, run, occurrence="graph:5", stage="read",
        code="tool_denied", retryable=True,
    )
    denied = await handoff_details(db_session, run, "graph:5")
    assert denied["next_action"] == "cancel"
    for cycle in range(6, 9):
        assert await begin_recovery(
            db_session, run, occurrence=f"graph:{cycle}", stage="respond",
            code="model_rate_limited", retryable=True,
        ) is (cycle < 8)
    total = await handoff_details(db_session, run, "graph:8")
    assert total["automatic_attempts"] == 5
    assert total["budget_exhausted"] is True
