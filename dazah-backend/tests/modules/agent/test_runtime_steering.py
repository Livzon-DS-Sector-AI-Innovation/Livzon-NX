import asyncio
import json
from contextlib import suppress
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from dazah_agent_runtime.workflow import Candidate, Plan, ProposedWrite, build_graph
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import delete, select

from app.core.database import get_db
from app.core.exceptions import AppException
from app.main import app_exception_handler
from app.modules.agent import runtime_api, runtime_checkpoint, worker
from app.modules.agent.access_scope import AgentAccessScopeService
from app.modules.agent.models import AgentMessage, AgentSession
from app.modules.agent.runtime_models import (
    RuntimeEvent,
    RuntimeInteraction,
    RuntimeRun,
)
from app.modules.agent.runtime_store import LEASE, record, utcnow
from app.modules.agent.schemas import AgentToolExecuteResponse
from app.platform.identity.deps import require_current_user
from app.platform.identity.models import User

OPERATION = "procurement.list_suppliers"
NARROWER = "只核对关键词为高新的供应商"


@pytest.fixture
async def run_api(mirror_session_factory, monkeypatch):
    factory = mirror_session_factory
    owner, peer, session_id, message_id, run_id = (uuid4() for _ in range(5))
    actor = [owner]
    async with factory.begin() as db:
        db.add_all([User(id=owner, name="Steering owner"), User(id=peer, name="Peer")])
        db.add(AgentSession(id=session_id, user_id=owner))
        await db.flush()
        user = await db.get(User, owner)
        db.add(AgentMessage(
            id=message_id, session_id=session_id, role="user", content="核对供应商",
            message_metadata={"grant_version": user.grant_version},
        ))
        db.add(RuntimeRun(
            id=run_id, session_id=session_id, message_id=message_id, user_id=owner,
            tenant_id="default", session_version=user.session_version,
            request_key=str(run_id), request_hash="fixture", status="running",
            fence=1, version=1, lease_until=utcnow() + LEASE, sequence=0,
        ))

    async def request_db():
        async with factory() as db:
            yield db

    async def request_user():
        async with factory() as db:
            return await db.get(User, actor[0])

    for module in (runtime_api, runtime_checkpoint, worker):
        monkeypatch.setattr(module, "async_session_factory", factory)
    monkeypatch.setattr(
        AgentAccessScopeService, "get_current_scope",
        AsyncMock(return_value=SimpleNamespace(tool_names=[OPERATION])),
    )
    app = FastAPI()
    app.add_exception_handler(AppException, app_exception_handler)
    app.include_router(runtime_api.router)
    app.dependency_overrides.update(
        {get_db: request_db, require_current_user: request_user},
    )
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test",
        ) as client:
            yield client, factory, run_id, actor, owner, peer
    finally:
        async with factory.begin() as db:
            for model in (RuntimeEvent, RuntimeInteraction):
                await db.execute(delete(model).where(model.run_id == run_id))
            await db.execute(delete(RuntimeRun).where(RuntimeRun.id == run_id))
            await db.execute(delete(AgentMessage).where(
                AgentMessage.session_id == session_id,
            ))
            await db.execute(delete(AgentSession).where(AgentSession.id == session_id))
            await db.execute(delete(User).where(User.id.in_([owner, peer])))


@pytest.mark.asyncio
async def test_steering_changes_remaining_read_plan_without_reusing_old_evidence(
    run_api, monkeypatch,
):
    client, factory, run_id, actor, owner, peer = run_api
    path = f"/runs/{run_id}"
    first_read = asyncio.Event()
    continue_read = asyncio.Event()
    reply_started = asyncio.Event()
    finish_reply = asyncio.Event()
    tool_params = []
    plans = []
    reply_prompts = []
    tool = SimpleNamespace(
        state="available", operation=OPERATION, summary="查询供应商",
        page_keys=[], permission_sources=[], result_kind="records", output_hint="",
    )
    monkeypatch.setattr(worker.AgentCapabilityViewService, "view", AsyncMock(
        return_value=SimpleNamespace(tools=[tool]),
    ))

    async def chat_json(messages, *, expected_keys, **_kwargs):
        payload = json.loads(messages[-1]["content"])
        query = NARROWER in payload["request"]
        if expected_keys == ["calls"]:
            plans.append(payload)
            return {"calls": [{"operation": OPERATION, "task": "核对授权供应商"}]}
        if expected_keys == ["arguments"]:
            return {"arguments": {"keyword": "高新"} if query else {}}
        assert expected_keys == ["action", "gap"]
        return {"action": "answer", "gap": "none"}

    async def stream_chat(messages, **_kwargs):
        reply_prompts.append(json.loads(messages[-1]["content"]))
        reply_started.set()
        await finish_reply.wait()
        yield {"type": "content", "text": "已按高新范围核对。"}

    async def execute_tool(_db, *, request):
        assert request.operation == OPERATION
        tool_params.append(request.params)
        if len(tool_params) == 1:
            first_read.set()
            await continue_read.wait()
            name = "先前全量查询结果"
        else:
            name = "高新供应商记录"
        return AgentToolExecuteResponse(
            ok=True, operation=OPERATION, data={"data": [{"name": name}]},
        )

    monkeypatch.setattr(worker, "llm_client", SimpleNamespace(
        chat_json=chat_json, stream_chat=stream_chat,
    ))
    work = worker.Work(run_id, 1)
    monkeypatch.setattr(work.service, "execute_tool", execute_tool)
    task = asyncio.create_task(work.run())
    try:
        await asyncio.wait_for(first_read.wait(), timeout=15)
        original = (await client.get(path)).json()
        assert original["steering_status"] == "available"
        request = {"expected_version": original["version"], "text": NARROWER}
        key = {"Idempotency-Key": str(uuid4())}
        actor[0] = peer
        foreign = await client.post(f"{path}/steering", json=request, headers=key)
        assert foreign.status_code == 404
        actor[0] = owner
        stale = await client.post(f"{path}/steering", json={
            **request, "expected_version": original["version"] - 1,
        }, headers=key)
        assert stale.status_code == 409
        assert stale.json()["detail"]["error_code"] == "AGENT_STEERING_VERSION"
        attempts = [key, {"Idempotency-Key": str(uuid4())}]
        responses = await asyncio.gather(*(
            client.post(f"{path}/steering", json=request, headers=headers)
            for headers in attempts
        ))
        assert sorted(response.status_code for response in responses) == [202, 409]
        winner = next(index for index, response in enumerate(responses)
                      if response.status_code == 202)
        accepted = responses[winner]
        key = attempts[winner]
        assert responses[1 - winner].json()["detail"]["error_code"] == (
            "AGENT_STEERING_VERSION"
        )
        assert accepted.status_code == 202
        assert accepted.json()["version"] == original["version"] + 1
        replayed = await client.post(f"{path}/steering", json=request, headers=key)
        assert replayed.status_code == 202
        assert replayed.json()["version"] == accepted.json()["version"]
        conflicting_key = await client.post(f"{path}/steering", json={
            **request, "text": "换一个查询范围",
        }, headers=key)
        assert conflicting_key.json()["detail"]["error_code"] == "AGENT_STEERING_KEY"
        pending = await client.post(f"{path}/steering", json={
            **request, "expected_version": accepted.json()["version"],
        }, headers={"Idempotency-Key": str(uuid4())})
        assert pending.json()["detail"]["error_code"] == "AGENT_STEERING_PENDING"
        assert (await client.get(path)).json()["steering_status"] == "pending"
        assert tool_params == [{}]

        continue_read.set()
        await asyncio.wait_for(reply_started.wait(), timeout=15)
        responding = (await client.get(path)).json()
        assert responding["steering_status"] == "unavailable"
        late = await client.post(f"{path}/steering", json={
            **request, "expected_version": responding["version"],
        }, headers={"Idempotency-Key": str(uuid4())})
        assert late.status_code == 409
        assert late.json()["detail"]["error_code"] == "AGENT_STEERING_UNAVAILABLE"
        assert tool_params == [{}, {"keyword": "高新"}]
        assert len(plans) == 2 and plans[-1]["confirmed_writes"] == []
        assert NARROWER in reply_prompts[0]["request"]
        evidence = json.dumps(reply_prompts[0]["evidence"], ensure_ascii=False)
        assert "高新供应商记录" in evidence
        assert "先前全量查询结果" not in evidence

        finish_reply.set()
        await asyncio.wait_for(task, timeout=15)
        response = await client.get(path)
        assert response.status_code == 200
        completed = response.json()
        assert completed["status"] == "completed"
        assert completed["result"]["message"]["content"] == "已按高新范围核对。"
        source, = completed["result"]["message"]["metadata"]["query_sources"]
        assert source["operation"] == OPERATION
        assert source["label"] and source["rows_returned"] == 1
        assert source["filtered_by"] == ["keyword"]
        assert "高新" not in json.dumps(source, ensure_ascii=False)
        events = await client.get(f"{path}/events")
        assert "event: steering_applied" in events.text
        assert NARROWER not in events.text
        assert key["Idempotency-Key"] not in events.text
        async with factory() as db:
            ledger = await db.scalars(select(RuntimeEvent).where(
                RuntimeEvent.run_id == run_id, RuntimeEvent.kind.like("steering_%"),
            ).order_by(RuntimeEvent.sequence))
            assert [event.kind for event in ledger] == [
                "steering_opened", "steering_queued",
                "steering_applied", "steering_closed",
            ]
    finally:
        if not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "state", ["unplanned", "purchase", "waiting_confirmation", "impersonated"],
)
async def test_non_read_only_runs_reject_steering(run_api, state):
    client, factory, run_id, *_ = run_api
    async with factory.begin() as db:
        run = await db.get(RuntimeRun, run_id)
        if state != "unplanned":
            record(db, run, "steering_opened", {"version": 1})
        if state == "purchase":
            run.replenishment = {"fixture": True}
        if state == "waiting_confirmation":
            run.status = state
        if state == "impersonated":
            run.impersonated = True
    response = await client.post(
        f"/runs/{run_id}/steering", json={"expected_version": 1, "text": NARROWER},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == (403 if state == "impersonated" else 409)
    if state != "impersonated":
        assert response.json()["detail"]["error_code"] == "AGENT_STEERING_UNAVAILABLE"


@pytest.mark.asyncio
@pytest.mark.parametrize("write_attempt", [False, True])
async def test_steering_resumes_from_checkpoint_without_routing_to_write(write_attempt):
    original = Plan(calls=[Candidate(operation=OPERATION)])
    tasks = []

    async def read(message, _candidate, child_id, _fault):
        tasks.append((message, child_id))
        return {"facts": "latest" if NARROWER in message else "superseded"}

    async def boundary(after, _open, _close):
        if tasks and after < 12:
            return {"sequence": 12, "text": NARROWER}
        return None

    proposed = (
        Plan(write=ProposedWrite(operation="procurement.test_write", arguments={}))
        if write_attempt else original
    )
    replan = AsyncMock(return_value=proposed)
    report = AsyncMock(return_value=False)
    answer = AsyncMock(return_value="done")
    saver = InMemorySaver()
    ports = dict(
        plan=AsyncMock(return_value=original), read=read, answer=answer,
        report_fault=report, verify_recovery=AsyncMock(), saver=saver,
        steering_boundary=boundary, steered_plan=replan,
    )
    config = {"configurable": {"thread_id": str(uuid4())}}
    first = build_graph(**ports)
    await first.ainvoke(
        {"message": "核对采购范围"}, config, interrupt_after=["collect"],
    )
    assert (await first.aget_state(config)).next == ("plan",)
    replan.assert_not_awaited()

    resumed = await build_graph(**ports).ainvoke(None, config)
    replan.assert_awaited_once()
    message, sequence = replan.await_args.args
    assert sequence == 12 and message.count(NARROWER) == 1
    if write_attempt:
        assert resumed["__interrupt__"]
        assert resumed["error"] == "business_write_denied"
        assert len(tasks) == 1
        answer.assert_not_awaited()
    else:
        assert [step for _, step in tasks] == ["1-1", "2-1"]
        assert resumed["response"] == "done"
        assert answer.await_args.args[1] == [{"facts": "latest"}]
