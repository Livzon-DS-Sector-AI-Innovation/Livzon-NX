import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from dazah_agent_runtime.workflow import (
    MAX_SUPPLEMENTAL_STEPS,
    Candidate,
    Plan,
    RecoverableAgentError,
    Review,
    ReviewInput,
    build_graph,
)
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import delete

from app.core.database import get_db
from app.core.llm.exceptions import LLMProviderError
from app.modules.agent import api, runtime_api, worker
from app.modules.agent.access_scope import AgentAccessScopeService
from app.modules.agent.models import AgentMessage, AgentSession
from app.modules.agent.runtime_models import (
    RuntimeEvent,
    RuntimeInteraction,
    RuntimeRun,
)
from app.modules.agent.runtime_store import record
from app.platform.identity.deps import require_current_user
from app.platform.identity.models import User

SUPPLIERS = "procurement.list_suppliers"
CONTRACTS = "procurement.list_contract_records"
REQUEST = "核对采购供应商及合同情况"


@pytest.mark.anyio
async def test_progress_time_and_verified_receipt_are_persisted(monkeypatch):
    run = SimpleNamespace(id=uuid4(), session_id=uuid4(), sequence=0, checkpoint={})
    user = SimpleNamespace(id=uuid4(), grant_version=1)
    events = []
    monkeypatch.setattr(
        worker, "record", lambda _db, _run, kind, data: events.append((kind, data))
    )
    worker.record_progress(None, run, "query-1", "query", "completed", "已核对")
    assert datetime.fromisoformat(events[0][1]["occurred_at"]).tzinfo is not None
    receipt = {"page_path": "/purchasing/request/office", "record_id": "rec-1"}

    async def save(_db, **values):
        return SimpleNamespace(
            id=uuid4(),
            content=values["content"],
            created_at=datetime.now(UTC),
            message_metadata=values["metadata"],
        )

    monkeypatch.setattr(
        worker,
        "AgentService",
        lambda _s: SimpleNamespace(repo=SimpleNamespace(add_message=save)),
    )
    await worker.complete(None, run, user, "已完成", facts={"business": receipt})
    assert run.result["message"]["metadata"]["business"] == receipt
    await worker.complete(
        None,
        run,
        user,
        "已通过",
        facts={"purchase_request_id": "r1", "purchase_status": "approved"},
    )
    assert run.result["message"]["metadata"]["business"]["record_id"] == "r1"


def review_input(evidence):
    return ReviewInput(
        evidence=evidence,
        attempts=[],
        pending=[],
        remaining=MAX_SUPPLEMENTAL_STEPS,
        checks={},
    )


@pytest.fixture
def review_worker(monkeypatch):
    run = SimpleNamespace(
        id=uuid4(), tool_calls=1, impersonated=False, sequence=0, checkpoint={},
    )
    user = SimpleNamespace(role="admin", id=uuid4())
    scope = SimpleNamespace(tool_names=[SUPPLIERS, CONTRACTS])
    specs = [worker.query_tool(name) for name in scope.tool_names]
    tools = [
        SimpleNamespace(
            operation=spec.name,
            summary=spec.summary,
            page_keys=list(spec.page_keys),
            state="available",
        )
        for spec in specs
        if spec is not None
    ]

    @asynccontextmanager
    async def transaction():
        yield

    @asynccontextmanager
    async def session():
        yield SimpleNamespace(begin=transaction, add=lambda _row: None)

    monkeypatch.setattr(worker, "async_session_factory", session)
    monkeypatch.setattr(worker, "locked_lease", AsyncMock(return_value=run))
    monkeypatch.setattr(worker, "live_identity", AsyncMock(return_value=(user, scope)))
    monkeypatch.setattr(worker, "list_sandbox_inputs", AsyncMock(return_value=[]))
    monkeypatch.setattr(
        worker.AgentCapabilityViewService,
        "view",
        AsyncMock(return_value=SimpleNamespace(tools=tools)),
    )
    work = worker.Work(run.id, 1)
    work.models.routes = {"planner": [None]}
    monkeypatch.setattr(work.models, "check_access", AsyncMock())
    return work, run


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("extra", "expected_status"),
    [
        ({"answer": "结果与指定范围一致", "evidence_summary": "查到一条"}, "completed"),
        ({"result": {"match": True}, "call": None}, "completed"),
        ({"action": "unexpected", "summary": "无效动作"}, "failed"),
        ({"rejection": "tool_denied", "summary": "模拟服务端字段"}, "failed"),
        ({"call": {"operation": SUPPLIERS}, "summary": "多余调用"}, "failed"),
        ({
            "action": "query", "gap": "coverage",
            "call": {"operation": SUPPLIERS, "unexpected": True},
        }, "failed"),
    ],
)
async def test_review_validates_decision_independently_of_explanatory_fields(
    monkeypatch, review_worker, extra, expected_status,
):
    work, _ = review_worker
    progress = AsyncMock()
    monkeypatch.setattr(work, "publish_progress", progress)
    model = AsyncMock(return_value={"action": "answer", "gap": "none", **extra})
    monkeypatch.setattr(worker, "llm_client", SimpleNamespace(chat_json=model))

    decision = await work.review_evidence(
        REQUEST, review_input([{"operation": SUPPLIERS, "facts": "已核实"}]),
    )

    assert progress.await_args.args[:3] == ("review-initial", "review", expected_status)
    expected_gap = "none" if expected_status == "completed" else "coverage"
    assert decision == Review(gap=expected_gap)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("request_text", "source_fields", "model_decision", "empty", "expected_action"),
    [
        (
            "沿用我以前设定的供应商筛选范围。",
            {"total": 0, "page": 1},
            {
                "action": "answer", "gap": "scope",
                "question": "你希望按哪家工厂筛选供应商？",
            },
            True, "ask",
        ),
        (
            "有多少供应商？",
            {"total": 0, "page": 1},
            {"action": "answer", "gap": "none"},
            True, "answer",
        ),
        (
            "用合同交叉核对供应商记录。",
            {"total": 0, "page": 1},
            {"action": "query", "gap": "comparison", "call": {"operation": CONTRACTS}},
            True, "query",
        ),
        (
            "供应商的下一页有什么记录？",
            {"total": 12, "page": 2},
            {"action": "answer", "gap": "coverage"},
            False, "answer",
        ),
        (
            "有多少供应商？",
            {"coverage": {"status": "timeout", "rows_read": 0, "pages_read": 1}},
            {"action": "answer", "gap": "coverage"},
            False, "answer",
        ),
    ],
)
async def test_review_distinguishes_user_input_from_a_complete_empty_result(
    monkeypatch, review_worker, request_text, source_fields, model_decision, empty,
    expected_action,
):
    work, _ = review_worker
    progress = AsyncMock()
    monkeypatch.setattr(work, "publish_progress", progress)
    model = AsyncMock(return_value=model_decision)
    monkeypatch.setattr(worker, "llm_client", SimpleNamespace(chat_json=model))
    source = {
        "operation": SUPPLIERS, "result_kind": "records", "rows_returned": 0,
        **source_fields,
    }
    context = review_input([{"operation": SUPPLIERS, "query_source": source}])

    decision = await work.review_evidence(request_text, context)

    prompt = json.loads(model.await_args.args[0][-1]["content"])
    assert prompt["confirmed_empty_queries"] == ([source] if empty else [])
    assert decision.action == expected_action
    if expected_action == "ask":
        question = "你希望按哪家工厂筛选供应商？"
        assert decision.question == question
        reply = AsyncMock(return_value=question)
        monkeypatch.setattr(work, "reply", reply)
        assert await work.reply_reviewed(request_text, context, decision) == question
        assert reply.await_args.kwargs["review"].question == question
        assert any(
            call.args[:3] == ("review-reply", "review", "started")
            and "向你确认缺少的条件" in call.args[3]
            for call in progress.await_args_list
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "gap"), [
    ("timeout", "coverage"), ("budget_exhausted", "coverage"),
    ("inconsistent", "conflict"), ("unavailable", "coverage"), ("complete", "none"),
])
async def test_review_cannot_clear_a_verified_scan_gap(
    monkeypatch, review_worker, status, gap,
):
    work, _ = review_worker
    monkeypatch.setattr(work, "publish_progress", AsyncMock())
    model = AsyncMock(return_value={"action": "answer", "gap": "none"})
    monkeypatch.setattr(worker, "llm_client", SimpleNamespace(chat_json=model))
    source = {
        "operation": SUPPLIERS, "result_kind": "records", "rows_returned": 2,
        "coverage": {"status": status, "rows_read": 2, "pages_read": 1},
    }
    context = review_input([{"operation": SUPPLIERS, "query_source": source}])
    assert await work.review_evidence(REQUEST, context) == Review(gap=gap)


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["answer", "ask", "query"])
async def test_review_uses_evidence_and_resumes_without_repeating_supplement(
    monkeypatch,
    review_worker,
    action,
):
    work, _ = review_worker
    first = {
        "operation": SUPPLIERS,
        "facts": "supplier-1",
        "query_fingerprints": ["internal"],
    }
    second = {"operation": CONTRACTS, "facts": "contract-active"}
    review = {"action": action, "gap": "none" if action == "answer" else "scope"}
    if action == "query":
        review = {**review, "call": {"operation": CONTRACTS, "arguments": {}}}
    if action == "ask":
        review["question"] = "你要核对哪个工厂的采购范围？"
    model = AsyncMock(side_effect=[review, {"action": "answer", "gap": "none"}])
    monkeypatch.setattr(worker, "llm_client", SimpleNamespace(chat_json=model))
    read = AsyncMock(return_value=first)
    supplement = AsyncMock(return_value=second)
    monkeypatch.setattr(work, "read", supplement)
    answer = AsyncMock(return_value="已核对")
    saver = InMemorySaver()
    config = {"configurable": {"thread_id": str(uuid4())}}
    ports = dict(
        plan=AsyncMock(return_value=Plan(calls=[Candidate(operation=SUPPLIERS)])),
        read=read,
        answer=AsyncMock(),
        report_fault=AsyncMock(),
        verify_recovery=AsyncMock(),
        saver=saver,
    )
    # Create a checkpoint with the pre-review graph and continue with the new graph.
    await build_graph(**ports).ainvoke(
        {"message": REQUEST}, config, interrupt_before=["collect"]
    )
    graph = build_graph(
        **ports,
        review=work.review_evidence,
        supplement=work.supplemental_read,
        reviewed_answer=answer,
    )
    await graph.ainvoke(None, config, interrupt_before=["respond"])
    result = await graph.ainvoke(None, config)
    assert model.await_count == (2 if action == "query" else 1)
    prompt = model.await_args_list[0].args[0][-1]["content"]
    assert "supplier-1" in prompt and "query_fingerprints" not in prompt
    read.assert_awaited_once()
    assert supplement.await_count == (1 if action == "query" else 0)
    actual_evidence = [first, second] if action == "query" else [first]
    assert result["evidence"] == actual_evidence
    assert answer.await_args.args[2].action == (
        "answer" if action == "query" else action
    )
    if action == "ask":
        assert answer.await_args.args[2].question == review["question"]
    assert result["response"] == "已核对"


@pytest.mark.asyncio
async def test_agent_reviews_each_step_and_corrects_a_failed_query(
    monkeypatch, review_worker
):
    work, _ = review_worker
    progress = AsyncMock()
    monkeypatch.setattr(work, "publish_progress", progress)

    async def planned_read(_message, candidate, step_id, _previous_fault):
        if candidate.operation == SUPPLIERS:
            raise RecoverableAgentError(
                "tool_parameters_invalid",
                query_input={"arguments": {"keyword": "旧关键词"}},
            )
        return {"operation": CONTRACTS, "facts": "合同有效", "child_id": step_id}

    checked = {
        "operation": SUPPLIERS,
        "facts": "供应商已核实",
        "child_id": "supplement-2",
    }
    tool = AsyncMock(
        side_effect=[RecoverableAgentError("tool_parameters_invalid"), checked]
    )
    monkeypatch.setattr(work, "read", tool)
    first_retry = {"operation": SUPPLIERS, "arguments": {"keyword": "候选关键词"}}
    corrected = {"operation": SUPPLIERS, "arguments": {"keyword": "已知供应商"}}
    model = AsyncMock(
        side_effect=[
            {"action": "query", "gap": "parameters", "call": first_retry},
            {"action": "query", "gap": "parameters", "call": corrected},
            {"action": "continue", "gap": "comparison"},
            {"action": "answer", "gap": "none"},
        ]
    )
    monkeypatch.setattr(worker, "llm_client", SimpleNamespace(chat_json=model))
    final = AsyncMock(return_value="供应商及合同已核实。")
    graph = build_graph(
        plan=AsyncMock(
            return_value=Plan(
                calls=[
                    Candidate(operation=SUPPLIERS, task="核实供应商"),
                    Candidate(operation=CONTRACTS, task="比对合同状态"),
                ]
            )
        ),
        read=AsyncMock(side_effect=planned_read),
        answer=AsyncMock(),
        report_fault=AsyncMock(),
        verify_recovery=AsyncMock(),
        saver=InMemorySaver(),
        review=work.review_evidence,
        supplement=work.supplemental_read,
        reviewed_answer=final,
    )
    result = await graph.ainvoke(
        {"message": REQUEST},
        {"configurable": {"thread_id": str(uuid4())}},
    )
    prompts = [
        json.loads(call.args[0][-1]["content"]) for call in model.await_args_list
    ]
    assert [len(prompt["execution_steps"]) for prompt in prompts] == [1, 2, 3, 4]
    assert prompts[0]["execution_steps"][0]["query_input"] == {
        "arguments": {"keyword": "旧关键词"},
    }
    failed = prompts[1]["execution_steps"][-1]
    assert failed["fault"] == "tool_parameters_invalid"
    assert failed["query_input"]["arguments"] == first_retry["arguments"]
    assert prompts[1]["execution_steps"][0]["review"] == {
        "action": "query", "gap": "parameters",
    }
    assert prompts[2]["evidence"] == [checked]
    assert prompts[2]["pending_plan"][0]["operation"] == CONTRACTS
    assert [item["step_id"] for item in prompts[3]["execution_steps"]] == [
        "1-1",
        "supplement-1",
        "supplement-2",
        "1-2",
    ]
    assert [call.args[0].arguments for call in tool.await_args_list] == [
        first_retry["arguments"],
        corrected["arguments"],
    ]
    assert [item["facts"] for item in result["evidence"]] == [
        "供应商已核实",
        "合同有效",
    ]
    assert len(final.await_args.args[1]["attempts"]) == 4
    check = final.await_args.args[1]["checks"]["1-2"]
    assert check == {"action": "answer", "gap": "none"}
    assert result["response"] == "供应商及合同已核实。"
    progress.assert_any_await(
        "query-supplement-1", "query", "failed",
        worker.QUERY_FAULT_PROGRESS["tool_parameters_invalid"],
    )


@pytest.mark.asyncio
async def test_review_stops_at_the_supplement_limit_and_retains_evidence():
    final = AsyncMock(return_value="目前只能核实部分范围。")
    review = AsyncMock(
        return_value=Review(
            action="query",
            gap="coverage",
            call=Candidate(operation=CONTRACTS),
        )
    )
    supplement = AsyncMock(return_value={"fault": "timeout"})
    first = {"operation": SUPPLIERS, "facts": "供应商已核实"}
    graph = build_graph(
        plan=AsyncMock(return_value=Plan(calls=[Candidate(operation=SUPPLIERS)])),
        read=AsyncMock(return_value=first),
        answer=AsyncMock(),
        report_fault=AsyncMock(),
        verify_recovery=AsyncMock(),
        saver=InMemorySaver(),
        review=review,
        supplement=supplement,
        reviewed_answer=final,
    )
    result = await graph.ainvoke(
        {"message": REQUEST},
        {"configurable": {"thread_id": str(uuid4())}},
    )
    assert supplement.await_count == MAX_SUPPLEMENTAL_STEPS
    assert review.await_count == MAX_SUPPLEMENTAL_STEPS + 1
    assert review.await_args.args[1]["remaining"] == 0
    assert result["evidence"] == [first]
    assert final.await_args.args[2] == Review(gap="coverage")


@pytest.mark.asyncio
async def test_review_skips_invalid_duplicate_and_unavailable_queries(
    monkeypatch, review_worker
):
    work, run = review_worker
    progress = AsyncMock()
    monkeypatch.setattr(work, "publish_progress", progress)
    read = AsyncMock()
    monkeypatch.setattr(work, "read", read)
    same = Review(action="query", gap="coverage", call=Candidate(operation=SUPPLIERS))
    initial = review_input([{"operation": SUPPLIERS}])
    result = await work.supplemental_read(REQUEST, same, initial, "supplement-1")
    assert result["fault"] == "duplicate_query"
    spec = worker.query_tool(SUPPLIERS)
    assert spec is not None
    recorded = [
        {
            "operation": SUPPLIERS,
            "query_fingerprints": [worker.query_fingerprint(spec, {"page": 1})],
        }
    ]
    context = review_input(recorded)
    result = await work.supplemental_read(REQUEST, same, context, "supplement-1")
    assert result["fault"] == "duplicate_query"
    read.assert_not_awaited()
    different = Review(
        action="query",
        gap="coverage",
        call=Candidate(operation=SUPPLIERS, arguments={"page": 2}),
    )
    read.return_value = {"operation": SUPPLIERS, "facts": "第二页"}
    result = await work.supplemental_read(REQUEST, different, context, "supplement-1")
    assert result == read.return_value
    assert read.await_args.args[0].arguments == {"page": 2}
    for code in ("tool_denied", "tool_budget_exhausted"):
        read.side_effect = RecoverableAgentError(code)
        result = await work.supplemental_read(
            REQUEST, same, review_input([]), "supplement-2"
        )
        assert result["fault"] == code
    read.side_effect = RecoverableAgentError("grant_changed")
    with pytest.raises(RecoverableAgentError, match="grant_changed"):
        await work.supplemental_read(REQUEST, same, review_input([]), "supplement-2")

    model = AsyncMock(
        side_effect=LLMProviderError("fixture model unavailable", status_code=503)
    )
    monkeypatch.setattr(worker, "llm_client", SimpleNamespace(chat_json=model))
    assert (await work.review_evidence(REQUEST, initial)).action == "answer"
    assert progress.await_args.args[:3] == ("review-initial", "review", "failed")
    run.tool_calls = worker.get_settings().AGENT_RUNTIME_MAX_TOOL_CALLS
    model.side_effect = None
    model.return_value = same.model_dump(mode="json")
    assert (await work.review_evidence(REQUEST, initial)).action == "answer"
    assert progress.await_args.args[:3] == ("review-initial", "review", "completed")
    assert '"authorized_queries": {}' in model.await_args.args[0][-1]["content"]


@pytest.mark.asyncio
async def test_supplement_recovery_does_not_dispatch_another_tool(
    monkeypatch,
    review_worker,
):
    work, _ = review_worker
    monkeypatch.setattr(work, "publish_progress", AsyncMock())
    already_dispatched = AsyncMock(return_value=4)
    session_factory = worker.async_session_factory

    @asynccontextmanager
    async def resumed_session():
        async with session_factory() as db:
            db.scalar = already_dispatched
            yield db

    monkeypatch.setattr(worker, "async_session_factory", resumed_session)
    execute = AsyncMock()
    monkeypatch.setattr(work.service, "execute_tool", execute)
    decision = Review(
        action="query",
        gap="comparison",
        call=Candidate(operation=CONTRACTS),
    )
    context = review_input([{"operation": SUPPLIERS}])
    result = await work.supplemental_read(REQUEST, decision, context, "supplement-1")
    assert result["fault"] == "supplement_already_dispatched"
    already_dispatched.assert_awaited_once()
    execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_progress_replay_and_history_obey_run_grants(
    mirror_session_factory, monkeypatch
):
    factory = mirror_session_factory
    owner, peer, session_id, message_id, run_id = (uuid4() for _ in range(5))
    interaction_id = uuid4()
    actor = owner
    planned = {"step_id": "plan-1", "stage": "plan", "text": "我会先核对供应商。"}
    query = {"step_id": "query-1-1", "stage": "query", "text": "正在查询供应商。"}
    now = datetime.now(UTC)
    timestamp = now.isoformat().replace("+00:00", "Z")
    monkeypatch.setattr(worker, "utcnow", lambda: now)
    latest_query = {
        "occurred_at": timestamp,
        "step_id": "query-2", "stage": "query", "status": "completed",
        "text": "已取得合同。", "sequence": 5,
    }
    failed_review = {
        "occurred_at": timestamp,
        "step_id": "review-2", "stage": "review", "status": "failed",
        "text": "未能核对合同。", "sequence": 7,
    }
    async with factory.begin() as db:
        account = User(id=owner, name="Progress owner", grant_version=1)
        db.add_all([account, User(id=peer, name="Progress peer")])
        db.add(AgentSession(id=session_id, user_id=owner))
        await db.flush()
        db.add(
            AgentMessage(
                id=message_id,
                session_id=session_id,
                role="user",
                content=REQUEST,
                message_metadata={"grant_version": 1},
            )
        )
        run = RuntimeRun(
            id=run_id,
            tenant_id="default",
            user_id=owner,
            session_id=session_id,
            message_id=message_id,
            session_version=account.session_version,
            request_key=str(run_id),
            request_hash="fixture",
            sequence=0,
            status="cancelled",
        )
        db.add(run)
        await db.flush()
        db.add(RuntimeInteraction(
            id=interaction_id, run_id=run_id, revision=1, kind="business_write",
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
            payload={"summary": "核对测试操作"},
        ))
        for step in (planned, query, query):
            record(db, run, "agent_progress", step)
        worker.record_progress(db, run, "query-2", "query", "started", "正在查询合同。")
        worker.record_progress(
            db, run, "query-2", "query", "completed", "已取得合同。",
        )
        worker.record_progress(
            db, run, "review-2", "review", "started", "正在核对合同。",
        )
        worker.record_progress(
            db, run, "review-2", "review", "failed", "未能核对合同。",
        )
        worker.record_progress(
            db, run, "query-3", "query", "started", "正在补查合同。",
        )
        record(db, run, "cancelled", {})

    async def request_db():
        async with factory() as db:
            yield db

    async def request_user():
        async with factory() as db:
            return await db.get(User, actor)

    monkeypatch.setattr(runtime_api, "async_session_factory", factory)
    monkeypatch.setattr(AgentAccessScopeService, "get_current_scope", AsyncMock())
    app = FastAPI()
    app.include_router(runtime_api.router)
    app.include_router(api.router)
    app.dependency_overrides.update(
        {get_db: request_db, require_current_user: request_user}
    )
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            run_path = f"/runs/{run_id}"
            session_path = f"/sessions/{session_id}"
            for status in (
                "queued", "running", "recovering", "waiting_input",
                "waiting_confirmation", "waiting_approval", "cancelled",
            ):
                async with factory.begin() as db:
                    stored = await db.get(RuntimeRun, run_id)
                    assert stored is not None
                    stored.status = status
                state = await client.get(session_path)
                assert state.status_code == 200
                steps = state.json()["data"]["run_progress"][0]["steps"]
                assert steps[:4] == [planned, query, latest_query, failed_review]
                assert steps[-1]["status"] == (
                    "failed" if status in {"cancelled", "waiting_input"} else "started"
                )
                assert state.json()["data"]["active_run"] == (
                    None if status == "cancelled"
                    else {"id": str(run_id), "message_id": str(message_id)}
                )
                if status == "waiting_confirmation":
                    resumed = await client.get(run_path)
                    assert resumed.status_code == 200
                    assert resumed.json()["interaction"]["id"] == str(interaction_id)
                    assert resumed.json()["interaction"]["revision"] == 1
            replay = await client.get(
                f"{run_path}/events", headers={"Last-Event-ID": "1"}
            )
            assert replay.status_code == 200
            assert "id: 1\n" not in replay.text
            assert replay.text.index("id: 2\n") < replay.text.index("event: cancelled")
            progress_events = [
                json.loads(line.removeprefix("data: "))["data"]
                for line in replay.text.splitlines() if line.startswith("data: ")
            ]
            assert [
                (event["step_id"], event["status"], event["sequence"])
                for event in progress_events if "status" in event
            ] == [
                ("query-2", "started", 4), ("query-2", "completed", 5),
                ("review-2", "started", 6), ("review-2", "failed", 7),
                ("query-3", "started", 8),
            ]
            run_progress = (await client.get(run_path)).json()["progress"]
            assert run_progress[-1] == {
                "occurred_at": timestamp,
                "step_id": "query-3", "stage": "query", "status": "failed",
                "text": "正在补查合同（任务已取消，步骤未完成）", "sequence": 8,
            }
            history = await client.get(session_path)
            assert history.status_code == 200
            assert history.json()["data"]["run_progress"] == [
                {
                    "run_id": str(run_id),
                    "message_id": str(message_id),
                    "steps": run_progress,
                }
            ]
            actor = peer
            assert (await client.get(run_path)).status_code == 404
            assert (await client.get(session_path)).status_code == 404
            actor = owner
            async with factory.begin() as db:
                account = await db.get(User, owner)
                account.grant_version = 2
                stored = await db.get(RuntimeRun, run_id)
                assert stored is not None
                stored.status = "running"
            assert (await client.get(f"{run_path}/events")).status_code == 403
            history = (await client.get(session_path)).json()["data"]
            assert history["run_progress"] == []
            assert history["active_run"] is None
    finally:
        async with factory.begin() as db:
            await db.execute(delete(RuntimeEvent).where(RuntimeEvent.run_id == run_id))
            await db.execute(
                delete(RuntimeInteraction).where(RuntimeInteraction.run_id == run_id)
            )
            await db.execute(delete(RuntimeRun).where(RuntimeRun.id == run_id))
            await db.execute(delete(AgentMessage).where(AgentMessage.id == message_id))
            await db.execute(delete(AgentSession).where(AgentSession.id == session_id))
            await db.execute(delete(User).where(User.id.in_([owner, peer])))
