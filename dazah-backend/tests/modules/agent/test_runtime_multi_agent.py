import asyncio
import json
from collections import Counter
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from dazah_agent_runtime.workflow import (
    Candidate,
    Plan,
    RecoverableAgentError,
    build_graph,
)
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import ValidationError

from app.core.llm.exceptions import LLMOutputError
from app.modules.agent import worker
from app.modules.agent.runtime_context import ReplyContext
from app.modules.agent.tools import tool_registry

CONFIG: RunnableConfig = {"configurable": {"thread_id": "multi-agent"}}


async def test_parallel_children_aggregate_in_plan_order():
    both_started = asyncio.Event()
    second_finished = asyncio.Event()
    starts = set()
    finishes = []
    plan = AsyncMock(return_value=Plan(calls=[
        Candidate(operation="module.first", task="first goal"),
        Candidate(operation="module.second", task="second goal"),
    ]))

    async def read(message, candidate, child_id, _previous_fault):
        assert message == "combined request"
        starts.add(child_id)
        if len(starts) == 2:
            both_started.set()
        await both_started.wait()
        if child_id == "1-1":
            await second_finished.wait()
        finishes.append(child_id)
        if child_id == "1-2":
            second_finished.set()
        return {"operation": candidate.operation, "facts": candidate.task}

    reply = AsyncMock(return_value="first goal + second goal")
    graph = build_graph(
        plan=plan, read=read, answer=reply, report_fault=AsyncMock(return_value=False),
        verify_recovery=AsyncMock(),
        saver=InMemorySaver(),
    )
    result = await asyncio.wait_for(
        graph.ainvoke({"message": "combined request"}, CONFIG), timeout=5
    )
    assert finishes == ["1-2", "1-1"]
    assert result["response"] == "first goal + second goal"
    reply.assert_awaited_once_with("combined request", [
        {"operation": "module.first", "facts": "first goal"},
        {"operation": "module.second", "facts": "second goal"},
    ])


async def test_completed_child_is_reused_after_sibling_interruption():
    saved = asyncio.Event()

    class ObservableSaver(InMemorySaver):
        async def aput_writes(self, config, writes, task_id, task_path=""):
            await super().aput_writes(config, writes, task_id, task_path)
            if any(
                channel == "children" and "1-1" in value for channel, value in writes
            ):
                saved.set()

    calls = Counter()

    async def read(_message, candidate, child_id, _previous_fault):
        calls[child_id] += 1
        if child_id == "1-2" and calls[child_id] == 1:
            await saved.wait()
            raise RuntimeError("interrupted sibling")
        return {"operation": candidate.operation}

    graph = build_graph(
        plan=AsyncMock(return_value=Plan(calls=[
            Candidate(operation="module.first"), Candidate(operation="module.second"),
        ])),
        read=read, answer=AsyncMock(return_value="resumed"),
        report_fault=AsyncMock(return_value=False), verify_recovery=AsyncMock(),
        saver=ObservableSaver(),
    )
    with pytest.raises(RuntimeError, match="interrupted sibling"):
        await asyncio.wait_for(
            graph.ainvoke({"message": "resume test"}, CONFIG, durability="sync"),
            timeout=5,
        )
    result = await asyncio.wait_for(
        graph.ainvoke(None, CONFIG, durability="sync"), timeout=5
    )
    assert result["response"] == "resumed"
    assert calls == {"1-1": 1, "1-2": 2}


async def test_denied_child_stops_aggregation():
    async def read(_message, candidate, _child_id, _previous_fault):
        if candidate.operation == "module.denied":
            raise RecoverableAgentError("tool_denied")
        return {"operation": candidate.operation, "facts": "visible"}

    answer = AsyncMock()
    report = AsyncMock(return_value=False)
    graph = build_graph(
        plan=AsyncMock(return_value=Plan(calls=[
            Candidate(operation="module.allowed"), Candidate(operation="module.denied"),
        ])),
        read=read, answer=answer, report_fault=report, verify_recovery=AsyncMock(),
        saver=InMemorySaver(),
    )
    result = await graph.ainvoke({"message": "mixed request"}, CONFIG)
    assert result["error"] == "tool_denied"
    assert result["evidence"] == [{"operation": "module.allowed", "facts": "visible"}]
    assert result["__interrupt__"]
    answer.assert_not_awaited()
    report.assert_awaited_once_with("tool_denied", "read", 1, False)


async def test_automatic_recovery_replays_only_failed_child_then_verifies():
    plan = AsyncMock(return_value=Plan(calls=[
        Candidate(operation="module.first"), Candidate(operation="module.second"),
    ]))
    answer = AsyncMock(return_value="verified")
    verify = AsyncMock()
    report = AsyncMock(return_value=True)
    calls: list[str] = []

    async def read(_message, candidate, _child_id, previous_fault):
        calls.append(candidate.operation)
        if candidate.operation == "module.second" and calls.count("module.second") == 1:
            raise RecoverableAgentError("tool_parameters_invalid", retryable=True)
        if candidate.operation == "module.second":
            assert previous_fault == "tool_parameters_invalid"
        return {"operation": candidate.operation}

    graph = build_graph(
        plan=plan, read=read, answer=answer, report_fault=report,
        verify_recovery=verify, saver=InMemorySaver(),
    )
    result = await graph.ainvoke({"message": "two reads"}, CONFIG)
    assert result["response"] == "verified"
    assert calls.count("module.first") == 1
    assert calls.count("module.second") == 2
    plan.assert_awaited_once()
    report.assert_awaited_once_with("tool_parameters_invalid", "read", 1, True)
    verify.assert_awaited_once_with(1)
    answer.assert_awaited_once_with("two reads", [
        {"operation": "module.first"}, {"operation": "module.second"},
    ])


async def test_parent_cannot_select_operation_outside_owner_catalog(monkeypatch):
    mock = AsyncMock(return_value={
        "calls": [
            {"operation": "procurement.list_purchase_requests", "task": "forged"},
        ],
    })
    monkeypatch.setattr(worker, "llm_client", SimpleNamespace(chat_json=mock))
    parent = worker.Work(uuid4(), 1)
    selection = worker.ModelSelection(None, AsyncMock())
    with pytest.raises(RecoverableAgentError, match="tool_unavailable"):
        await parent._build_plan("request", [
            {"operation": "procurement.list_suppliers", "summary": "allowed"},
        ], selection)


async def test_planner_does_not_clarify_history_before_the_reply_stage(monkeypatch):
    model = AsyncMock(return_value={
        "calls": [],
        "clarification": "请重新提供之前记录的编号。",
    })
    monkeypatch.setattr(worker, "llm_client", SimpleNamespace(chat_json=model))
    parent = worker.Work(uuid4(), 1)
    plan = await parent._build_plan(
        "刚才的编号是什么？", [], worker.ModelSelection(None, AsyncMock()),
    )
    assert plan.calls == []
    assert not plan.clarification


async def test_production_summary_planner_preserves_range_and_local_date(monkeypatch):
    operation = "production.get_plan_statistics"
    page_key = "production:plan:sales-plan"
    spec = tool_registry.require(operation)
    request = "汇总最近两个月各车间生产计划"
    task = "统计 2026-10-01 到 2026-11-30 的生产计划"
    params = {"date_from": "2026-10-01", "date_to": "2026-11-30"}
    monkeypatch.setattr(
        worker, "utcnow", lambda: datetime(2026, 11, 30, 18, tzinfo=UTC),
    )
    model = AsyncMock(side_effect=[
        {"calls": [{"operation": operation, "task": task, "page_key": page_key}]},
        {"arguments": params},
    ])
    monkeypatch.setattr(worker, "llm_client", SimpleNamespace(chat_json=model))
    work = worker.Work(uuid4(), 1)
    selection = worker.ModelSelection(None, AsyncMock())
    plan = await work._build_plan(
        request,
        [{
            "operation": operation, "page_keys": [page_key],
            "result_kind": spec.result_kind, "output_hint": spec.output_hint,
        }],
        selection,
    )
    candidate, = plan.calls
    parameters = await work._child_parameters(request, candidate, spec, selection)
    assert parameters.arguments == params
    assert not parameters.read_all_pages
    planner, child = (call.args[0] for call in model.await_args_list)
    assert "优先用同一数据源的汇总工具" in planner[0]["content"]
    assert json.loads(planner[1]["content"])["today"] == "2026-12-01"
    child_payload = json.loads(child[1]["content"])
    assert child_payload["today"] == "2026-12-01"
    assert child_payload["task"] == task
    assert child_payload["assigned_tool"] == operation


async def test_planner_distinguishes_preview_only_from_confirmed_followup(monkeypatch):
    operation = "hr.backfill_monthly_training"
    page = "hr:training:plan-tracking"
    model = AsyncMock(return_value={
        "calls": [],
        "write": {
            "operation": operation, "page_key": page,
            "arguments": {"department": "合成培训组", "year": 2027, "month": 10},
        },
    })
    monkeypatch.setattr(worker, "llm_client", SimpleNamespace(chat_json=model))
    parent = worker.Work(uuid4(), 1)
    message = "先给我看一下漏的跟踪行，我确认后你再补。"
    selection = worker.ModelSelection(None, AsyncMock())
    plan = await parent._build_plan(
        message, [], selection,
        writes=[{"operation": operation, "preview": "hr.review_monthly_training"}],
    )
    assert not plan.calls and plan.write is not None
    assert plan.write.operation == operation
    instruction = model.await_args.args[0][0]["content"]
    assert "明确要求确认后再执行，已经是在请求准备写入" in instruction
    assert "有漏的先告诉我应该补哪几项" in instruction
    with pytest.raises(RecoverableAgentError, match="business_write_denied"):
        await parent._build_plan(message, [], selection, writes=[])


async def test_planner_rejects_an_unauthorized_page_for_a_shared_tool(monkeypatch):
    operation = "warehouse.list_page_records"
    allowed_page = "warehouse:materials:raw-detail"
    other_page = "warehouse:materials:packaging-detail"
    model = AsyncMock(return_value={
        "calls": [{"operation": operation, "task": "翻页", "page_key": other_page}],
    })
    monkeypatch.setattr(worker, "llm_client", SimpleNamespace(chat_json=model))
    parent = worker.Work(uuid4(), 1)
    with pytest.raises(RecoverableAgentError, match="tool_denied"):
        await parent._build_plan(
            "看下一页", [{"operation": operation, "page_keys": [allowed_page]}],
            worker.ModelSelection(None, AsyncMock()),
        )


@pytest.mark.parametrize(("message", "preserve"), [
    ("再在同一来源只查验证关键字，按 keyword 字段筛选。", True),
    ("继续查同一来源的第 55 页。", True),
    ("同一来源改为查询联系人明细。", False),
])
async def test_planner_preserves_verified_query_for_page_and_filter_only_changes(
    monkeypatch, message, preserve,
):
    page = "hr:employee-management:feishu-contacts"
    aggregate = "hr.list_contact_departments"
    contacts = "hr.list_contacts"
    context = ReplyContext([], verified_query_history=[{
        "messages_ago": 1,
        "sources": [
            {"operation": aggregate, "result_kind": "records", "page_key": page},
        ],
    }])

    async def model(messages, **_kwargs):
        payload = json.loads(messages[-1]["content"])
        offered = [item["operation"] for item in payload["available_queries"]]
        assert offered == ([aggregate] if preserve else [aggregate, contacts])
        return {"calls": [{"operation": aggregate if preserve else contacts}]}

    monkeypatch.setattr(worker, "llm_client", SimpleNamespace(chat_json=model))
    plan = await worker.Work(uuid4(), 1)._build_plan(
        message,
        [{"operation": name, "page_keys": [page]} for name in (aggregate, contacts)],
        worker.ModelSelection(None, AsyncMock()),
        context=context,
    )
    assert [(call.operation, call.page_key) for call in plan.calls] == [
        (aggregate, page) if preserve else (contacts, None),
    ]


@pytest.mark.parametrize("allowed", [True, False])
async def test_continuation_cannot_switch_source_or_offer_writes(monkeypatch, allowed):
    page = "hr:employee-management:feishu-contacts"
    operation = "hr.list_contacts"
    source = {"operation": operation, "result_kind": "records", "page_key": page}
    context = ReplyContext([], verified_query_history=[{
        "messages_ago": 1, "sources": [source],
    }])
    model = AsyncMock(return_value={"calls": []})
    monkeypatch.setattr(worker, "llm_client", SimpleNamespace(chat_json=model))
    candidates = [{"operation": "hr.list_contact_departments", "page_keys": [page]}]
    if allowed:
        candidates.append({"operation": operation, "page_keys": [page]})
    plan = await worker.Work(uuid4(), 1)._build_plan(
        "请查询同一来源第 3 页，每页 2 条，沿用原筛选条件。", candidates,
        worker.ModelSelection(None, AsyncMock()), context=context,
        writes=[{"operation": "sample.create_record"}],
    )
    assert plan.write is None
    if not allowed:
        assert not plan.calls
        model.assert_not_awaited()
    else:
        payload = json.loads(model.await_args.args[0][-1]["content"])
        assert payload["confirmed_writes"] == []
        offered = [item["operation"] for item in payload["available_queries"]]
        assert offered == [operation]


async def test_child_keeps_explicit_page_size_and_filters_on_continuation(monkeypatch):
    model = AsyncMock(return_value={
        "arguments": {"page": 1, "page_size": 20, "status": "1"},
        "read_all_pages": True, "group_by": "department",
    })
    monkeypatch.setattr(worker, "llm_client", SimpleNamespace(chat_json=model))
    spec = tool_registry.require("hr.list_contacts")
    work = worker.Work(uuid4(), 1)
    context = ReplyContext([], verified_query_history=[{
        "messages_ago": 1, "sources": [{
            "operation": spec.name, "result_kind": "records", "filtered_by": ["status"],
        }],
    }])
    monkeypatch.setattr(work, "conversation_context", AsyncMock(return_value=context))
    message = "请查询同一来源第 3 页，每页 2 条，沿用原筛选条件。"
    candidate = Candidate(operation=spec.name, task="核对在职联系人")
    selection = worker.ModelSelection(None, AsyncMock())
    parameters = await work._child_parameters(
        message, candidate, spec, selection,
    )
    assert parameters.arguments == {"page": 3, "page_size": 2, "status": "1"}
    assert not parameters.read_all_pages and parameters.group_by is None
    model.return_value = {"arguments": {}}
    with pytest.raises(LLMOutputError, match="遗漏"):
        await work._child_parameters(message, candidate, spec, selection)


@pytest.mark.parametrize("allow_read", [True, False])
async def test_explicit_same_source_filter_is_not_dropped_by_empty_plan(
    monkeypatch, allow_read,
):
    operation = "hr.list_contact_departments"
    page = "hr:employee-management:feishu-contacts"
    history = ReplyContext([], verified_query_history=[{
        "messages_ago": 1,
        "sources": [
            {"operation": operation, "result_kind": "records", "page_key": page},
        ],
    }])
    message = "再在同一来源只查 E2E-NO-RECORD，按 keyword 字段筛选。"
    if not allow_read:
        message += "不要调用工具。"
    monkeypatch.setattr(
        worker,
        "llm_client",
        SimpleNamespace(chat_json=AsyncMock(return_value={"calls": []})),
    )
    result = await worker.Work(uuid4(), 1)._build_plan(
        message, [{"operation": operation, "page_keys": [page]}],
        worker.ModelSelection(None, AsyncMock()), context=history,
    )
    assert [(call.operation, call.page_key) for call in result.calls] == (
        [(operation, page)] if allow_read else []
    )


@pytest.mark.parametrize("forged", [
    {"operation": "procurement.list_purchase_requests"},
    {"subject": {"user_id": "another user"}},
])
async def test_child_model_cannot_change_assigned_operation_or_subject(
    monkeypatch, forged
):
    mock = AsyncMock(return_value={"arguments": {}, **forged})
    monkeypatch.setattr(worker, "llm_client", SimpleNamespace(chat_json=mock))
    parent = worker.Work(uuid4(), 1)
    spec = tool_registry.require("procurement.list_suppliers")
    with pytest.raises(ValidationError):
        await parent._child_parameters(
            "request", Candidate(operation=spec.name, task="lookup"), spec,
            worker.ModelSelection(None, AsyncMock()),
        )


async def test_child_rejects_replacing_an_explicit_business_filter(monkeypatch):
    model = AsyncMock(return_value={"arguments": {"product_name": "E2E-NO-RECORD"}})
    monkeypatch.setattr(worker, "llm_client", SimpleNamespace(chat_json=model))
    work = worker.Work(uuid4(), 1)
    spec = tool_registry.require("production.list_plans")
    candidate = Candidate(operation=spec.name, task="筛选生产排产计划")
    request = "再在同一来源只查 E2E-NO-RECORD，按 workshop 字段筛选。"
    selection = worker.ModelSelection(None, AsyncMock())
    with pytest.raises(LLMOutputError, match="遗漏"):
        await work._child_parameters(request, candidate, spec, selection)
    model.return_value = {"arguments": {"workshop": "E2E-NO-RECORD"}}
    parameters = await work._child_parameters(request, candidate, spec, selection)
    assert parameters.arguments == {
        "workshop": "E2E-NO-RECORD",
    }


@pytest.mark.parametrize(("message_grant", "expected"), [
    (1, "grant_changed"),
    (2, "tool_denied"),
])
async def test_child_checks_current_owner_grant_and_tool_scope(
    monkeypatch, message_grant, expected
):
    owner_id = uuid4()
    row = SimpleNamespace(
        user_id=owner_id, session_version=1, tenant_id="tenant", message_id=uuid4()
    )
    user = SimpleNamespace(
        id=owner_id, is_deleted=False, status="active", session_version=1,
        tenant_key="tenant", grant_version=2,
    )
    checkpoint_message = SimpleNamespace(
        message_metadata={"grant_version": message_grant}
    )
    db = SimpleNamespace(get=AsyncMock(side_effect=[user, checkpoint_message]))
    scope = AsyncMock(return_value=SimpleNamespace(tool_names=[]))
    monkeypatch.setattr(worker.AgentAccessScopeService, "get_current_scope", scope)
    tool = tool_registry.require("procurement.list_suppliers")

    with pytest.raises(RecoverableAgentError, match=expected):
        await worker.live_user(db, row, tool=tool)
    if message_grant != user.grant_version:
        scope.assert_not_awaited()
    else:
        scope.assert_awaited_once_with(db, user=user)
