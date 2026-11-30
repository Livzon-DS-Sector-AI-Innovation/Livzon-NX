import asyncio
from contextlib import asynccontextmanager
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from dazah_agent_runtime.workflow import Candidate, RecoverableAgentError
from fastapi import HTTPException
from sqlalchemy import delete, select

from app.core.config import get_settings
from app.modules.agent import runtime_store, worker
from app.modules.agent.access_scope import AgentAccessScopeService
from app.modules.agent.models import AgentMessage, AgentSession
from app.modules.agent.runtime_models import RuntimeEvent, RuntimeRun
from app.modules.agent.schemas import AgentChatRequest, AgentToolExecuteResponse
from app.platform.identity.models import User


async def _enqueue_for_scheduling(db, user, label, ready_at):
    run = await runtime_store.create_run(
        db, request=AgentChatRequest(message=label), user=user,
        key=label, impersonated=False,
    )
    run.created_at = ready_at
    return run


@pytest.mark.asyncio
async def test_dispatch_rotates_between_owners_after_short_runs(
    db_session, monkeypatch
):
    monkeypatch.setattr(AgentAccessScopeService, "get_current_scope", AsyncMock())
    now = runtime_store.utcnow()
    monkeypatch.setattr(runtime_store, "utcnow", lambda: now)
    users = [User(name=f"Scheduler owner {i}") for i in range(3)]
    db_session.add_all(users)
    await db_session.flush()

    owners = (0, 0, 0, 1, 1, 2)
    queued = [
        await _enqueue_for_scheduling(
            db_session, users[owner], f"fair-{i}", now + timedelta(milliseconds=i)
        )
        for i, owner in enumerate(owners)
    ]
    for index in (0, 3, 5, 1, 4, 2):
        now += timedelta(seconds=1)
        row = queued[index]
        assert await runtime_store.claim(db_session) == (row.id, 1)
        row.status = "completed"
        row.lease_until = None
    assert await runtime_store.claim(db_session) is None


@pytest.mark.asyncio
async def test_waiting_work_advances_during_new_idle_owner_arrivals(
    db_session, monkeypatch
):
    monkeypatch.setattr(AgentAccessScopeService, "get_current_scope", AsyncMock())
    now = runtime_store.utcnow()
    monkeypatch.setattr(runtime_store, "utcnow", lambda: now)
    settings = get_settings().model_copy(
        update={"AGENT_RUNTIME_CONCURRENT_RUN_LIMIT": 2}
    )
    monkeypatch.setattr(runtime_store, "get_settings", lambda: settings)
    owner = User(name="Scheduler busy owner")
    peers = [User(name=f"Scheduler newcomer {i}") for i in range(4)]
    db_session.add_all([owner, *peers])
    await db_session.flush()
    long = await _enqueue_for_scheduling(db_session, owner, "long", now)
    assert await runtime_store.claim(db_session) == (long.id, 1)
    waiting = await _enqueue_for_scheduling(db_session, owner, "old", now)

    for i in range(3):
        now += timedelta(seconds=4)
        peer = await _enqueue_for_scheduling(db_session, peers[i], f"new-{i}", now)
        assert await runtime_store.claim(db_session) == (peer.id, 1)
        peer.status = "completed"
        peer.lease_until = None

    now += timedelta(seconds=4)
    later = await _enqueue_for_scheduling(db_session, peers[3], "later", now)
    assert await runtime_store.claim(db_session) == (waiting.id, 1)
    assert long.status == "running"
    assert await runtime_store.claim(db_session) == (later.id, 1)


@pytest.mark.asyncio
async def test_resumed_run_queues_by_resume_time(db_session, monkeypatch):
    monkeypatch.setattr(AgentAccessScopeService, "get_current_scope", AsyncMock())
    now = runtime_store.utcnow()
    monkeypatch.setattr(runtime_store, "utcnow", lambda: now)
    owner, peer = User(name="Resumed owner"), User(name="Queued peer")
    db_session.add_all([owner, peer])
    await db_session.flush()
    resumed = await _enqueue_for_scheduling(
        db_session, owner, "resumed", now - timedelta(hours=1)
    )
    resumed.claims = 1
    resumed.fence = 1
    resumed.updated_at = now
    earlier = await _enqueue_for_scheduling(
        db_session, peer, "recent", now - timedelta(seconds=1)
    )

    assert await runtime_store.claim(db_session) == (earlier.id, 1)
    assert await runtime_store.claim(db_session) == (resumed.id, 2)
    assert resumed.claims == 2


@pytest.mark.asyncio
async def test_parallel_claimants_skip_locked_head_and_respect_owner_cap(
    mirror_session_factory, monkeypatch
):
    monkeypatch.setattr(AgentAccessScopeService, "get_current_scope", AsyncMock())
    settings = get_settings().model_copy(
        update={"AGENT_RUNTIME_CONCURRENT_RUN_LIMIT": 1}
    )
    monkeypatch.setattr(runtime_store, "get_settings", lambda: settings)
    factory = mirror_session_factory
    users = [User(name=f"Parallel scheduler {i}") for i in range(3)]
    async with factory.begin() as db:
        db.add_all(users)
        await db.flush()
        user_ids = [user.id for user in users]
        start = runtime_store.utcnow()
        run_ids = [
            (await _enqueue_for_scheduling(
                db, users[owner], f"parallel-{i}", start + timedelta(milliseconds=i)
            )).id
            for i, owner in enumerate((0, 0, 1, 1, 2))
        ]

    async def claim_one():
        async with factory.begin() as db:
            return await runtime_store.claim(db)

    try:
        async with factory.begin() as locker:
            await locker.get(RuntimeRun, run_ids[2], with_for_update=True)
            results = await asyncio.wait_for(
                asyncio.gather(claim_one(), claim_one(), claim_one()), timeout=10
            )
            assert set(results) == {(run_ids[0], 1), (run_ids[4], 1), None}
        assert await claim_one() == (run_ids[2], 1)
        assert await claim_one() is None
    finally:
        async with factory.begin() as db:
            sessions = select(AgentSession.id).where(AgentSession.user_id.in_(user_ids))
            await db.execute(
                delete(RuntimeEvent).where(RuntimeEvent.run_id.in_(run_ids))
            )
            await db.execute(delete(RuntimeRun).where(RuntimeRun.id.in_(run_ids)))
            await db.execute(
                delete(AgentMessage).where(AgentMessage.session_id.in_(sessions))
            )
            await db.execute(delete(AgentSession).where(AgentSession.id.in_(sessions)))
            await db.execute(delete(User).where(User.id.in_(user_ids)))


@pytest.mark.asyncio
async def test_runtime_caps_admission_prefers_an_idle_owner_and_bounds_recovery(
    db_session, monkeypatch
):
    settings = get_settings().model_copy(
        update={
            "AGENT_RUNTIME_OPEN_RUN_LIMIT": 2,
            "AGENT_RUNTIME_CONCURRENT_RUN_LIMIT": 1,
            "AGENT_RUNTIME_MAX_CLAIMS": 1,
        }
    )
    monkeypatch.setattr(runtime_store, "get_settings", lambda: settings)

    async def scope(self, db, *, user):
        return None

    monkeypatch.setattr(AgentAccessScopeService, "get_current_scope", scope)
    tenant = f"g-{uuid4().hex}"
    owner = User(name="治理测试甲", tenant_key=tenant)
    peer = User(name="治理测试乙", tenant_key=tenant)
    db_session.add_all([owner, peer])
    await db_session.flush()

    async def enqueue(user, key):
        return await runtime_store.create_run(
            db_session, request=AgentChatRequest(message=key), user=user,
            key=key, impersonated=False,
        )

    first = await enqueue(owner, "队列一")
    waiting = await enqueue(owner, "队列二")
    first.created_at = waiting.created_at - timedelta(seconds=1)
    assert (await enqueue(owner, "队列一")).id == first.id
    with pytest.raises(HTTPException) as rejected:
        await enqueue(owner, "超额")
    assert rejected.value.status_code == 429
    assert rejected.value.detail["error_code"] == "AGENT_OPEN_RUN_LIMIT"

    assert (await runtime_store.claim(db_session))[0] == first.id
    next_owner = await enqueue(peer, "另一用户")
    settings.AGENT_RUNTIME_CONCURRENT_RUN_LIMIT = 2
    assert (await runtime_store.claim(db_session))[0] == next_owner.id
    settings.AGENT_RUNTIME_CONCURRENT_RUN_LIMIT = 1
    assert await runtime_store.claim(db_session) is None

    first.lease_until = runtime_store.utcnow() - timedelta(seconds=1)
    usage = await runtime_store.runtime_usage(db_session, tenant, owner.id)
    assert (usage.open_runs, usage.running, usage.queued, usage.recovery_due) == (
        2, 0, 1, 1
    )
    assert await runtime_store.claim(db_session) is None
    await db_session.flush()
    assert first.status == "failed"
    assert first.claims == 1
    assert first.fault_code == "recovery_budget_exhausted"
    with pytest.raises(runtime_store.LeaseLostError):
        await runtime_store.locked_lease(db_session, first.id, 1)
    failure = await db_session.scalar(
        select(RuntimeEvent).where(
            RuntimeEvent.run_id == first.id, RuntimeEvent.kind == "failed"
        )
    )
    assert failure.data == {"fault_code": "recovery_budget_exhausted"}
    assert (await runtime_store.claim(db_session))[0] == waiting.id

    remaining = (await db_session.scalars(
        select(RuntimeRun.status).where(RuntimeRun.tenant_id == tenant)
    )).all()
    assert sorted(remaining) == ["failed", "running", "running"]


@pytest.mark.asyncio
async def test_worker_rejects_tool_calls_over_the_configured_limit(monkeypatch):
    settings = get_settings().model_copy(update={"AGENT_RUNTIME_MAX_TOOL_CALLS": 1})
    monkeypatch.setattr(worker, "get_settings", lambda: settings)

    @asynccontextmanager
    async def transaction():
        yield

    @asynccontextmanager
    async def session():
        yield SimpleNamespace(begin=transaction)

    monkeypatch.setattr(worker, "async_session_factory", session)
    monkeypatch.setattr(
        worker, "locked_lease", AsyncMock(return_value=SimpleNamespace(tool_calls=1))
    )
    work = worker.Work(uuid4(), 1)
    execute = AsyncMock()
    monkeypatch.setattr(work.service, "execute_tool", execute)
    with pytest.raises(RecoverableAgentError, match="tool_budget_exhausted"):
        await work.read(Candidate(operation="procurement.list_suppliers"))
    execute.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("authorized", [True, False])
async def test_recovering_read_checks_current_grant_before_dispatch(
    monkeypatch, authorized
):
    operation = "procurement.list_suppliers"
    owner_id, run_id = uuid4(), uuid4()
    owner = SimpleNamespace(
        id=owner_id, status="active", is_deleted=False, session_version=1,
        tenant_key="tenant", grant_version=2,
    )
    row = SimpleNamespace(
        id=run_id, user_id=owner_id, status="recovering", fence=1, tool_calls=0,
        lease_until=runtime_store.utcnow() + timedelta(seconds=30),
        tenant_id=owner.tenant_key, session_version=owner.session_version,
        message_id=uuid4(), session_id=uuid4(),
    )
    message = SimpleNamespace(message_metadata={"grant_version": owner.grant_version})
    entities = {
        worker.RuntimeRun: row, worker.User: owner, worker.AgentMessage: message,
    }

    @asynccontextmanager
    async def transaction():
        yield

    @asynccontextmanager
    async def session():
        yield SimpleNamespace(
            begin=transaction,
            get=AsyncMock(side_effect=lambda model, _: entities[model]),
        )

    grants = SimpleNamespace(tool_names=[operation])
    revoked = SimpleNamespace(tool_names=[])
    monkeypatch.setattr(
        AgentAccessScopeService, "get_current_scope",
        AsyncMock(side_effect=[grants] * 3 if authorized else [grants, revoked]),
    )
    monkeypatch.setattr(worker, "async_session_factory", session)
    monkeypatch.setattr(worker, "locked_lease", AsyncMock(return_value=row))
    monkeypatch.setattr(worker, "record", lambda *_args, **_kwargs: None)
    work = worker.Work(run_id, row.fence)
    result = AgentToolExecuteResponse(operation=operation, ok=True, data=[])
    execute = AsyncMock(return_value=result)
    monkeypatch.setattr(work.service, "execute_tool", execute)

    if authorized:
        result = await work.read(Candidate(operation=operation))
        assert result["operation"] == operation
        assert execute.await_args.kwargs["request"].subject.user_id == owner_id
    else:
        with pytest.raises(RecoverableAgentError, match="tool_denied"):
            await work.read(Candidate(operation=operation))
        execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_worker_uses_configured_execution_deadline(monkeypatch):
    settings = get_settings().model_copy(
        update={"AGENT_RUNTIME_EXECUTION_TIMEOUT_SECONDS": 1}
    )
    monkeypatch.setattr(worker, "get_settings", lambda: settings)
    work = worker.Work(uuid4(), 1)
    fail = AsyncMock()
    monkeypatch.setattr(work, "fail", fail)
    monkeypatch.setattr(work, "invoke", asyncio.Event().wait)
    await asyncio.wait_for(work.run(), timeout=3)
    fail.assert_awaited_once_with("active_budget_exhausted")
