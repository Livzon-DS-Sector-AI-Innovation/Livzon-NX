import json
from contextlib import asynccontextmanager
from datetime import timedelta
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
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.modules.agent import worker
from app.modules.agent.runtime_query_evidence import (
    MAX_QUERY_EVIDENCE_CHARS,
    describe_query_result,
    fit_query_evidence,
)
from app.modules.agent.runtime_store import utcnow
from app.modules.agent.schemas import AgentToolExecuteResponse
from app.modules.agent.tool_registration import ensure_agent_tools_registered
from app.modules.agent.tools import tool_registry


def _query_worker(monkeypatch, operation, data, *, page_key=None):
    row = SimpleNamespace(
        id=uuid4(),
        status="running", fence=1, lease_until=utcnow() + timedelta(seconds=30),
        user_id=uuid4(), tenant_id="default", session_id=uuid4(), tool_calls=0,
    )

    @asynccontextmanager
    async def transaction():
        yield

    @asynccontextmanager
    async def session():
        yield SimpleNamespace(begin=transaction, get=AsyncMock(return_value=row))

    monkeypatch.setattr(worker, "async_session_factory", session)
    monkeypatch.setattr(worker, "locked_lease", AsyncMock(return_value=row))
    monkeypatch.setattr(
        worker, "live_user", AsyncMock(return_value=SimpleNamespace(id=row.user_id))
    )
    monkeypatch.setattr(worker, "record", lambda *_args, **_kwargs: None)
    work = worker.Work(row.id, row.fence)
    execute = AsyncMock(
        return_value=AgentToolExecuteResponse(
            operation=operation, ok=True, data=data, meta={"page_key": page_key},
        )
    )
    monkeypatch.setattr(work.service, "execute_tool", execute)
    return work, execute


def _unrelated_materials():
    return [
        {"code": f"OTHER-{index:03}", "name": "无关物料" * 25}
        for index in range(160)
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("contains_material", [True, False])
async def test_large_inventory_list_does_not_pause_an_exact_lookup(
    monkeypatch, contains_material
):
    operation = "warehouse.list_raw_materials"
    data = _unrelated_materials()
    target = {"code": "AGENT-DEMO-M01", "available": 12, "unit": "件"}
    if contains_material:
        data.append(target)
    work, execute = _query_worker(monkeypatch, operation, data)

    evidence = await work.execute_child(
        "查询 AGENT-DEMO-M01 的库存", Candidate(operation=operation), "1-1",
    )

    execute.assert_awaited_once()
    assert json.loads(evidence["facts"]) == ([target] if contains_material else [])
    assert evidence["result_window"] == {
        "source_rows": len(data),
        "included_rows": int(contains_material),
        "selection": "exact_identifiers",
    }
    assert evidence["query_source"]["rows_returned"] == len(data)
    assert evidence["query_source"]["rows_presented"] == int(contains_material)
    assert "total" not in evidence["query_source"]


@pytest.mark.asyncio
async def test_interrupted_inventory_flow_can_resume_and_answer(monkeypatch):
    operation = "warehouse.list_raw_materials"
    target = {"code": "AGENT-DEMO-M01", "available": 12, "unit": "件"}
    work, execute = _query_worker(
        monkeypatch, operation, [*_unrelated_materials(), target],
    )
    async def no_evidence_before_fix(*_args):
        raise RecoverableAgentError("tool_result_too_large")

    async def answer(_message, evidence):
        assert json.loads(evidence[0]["facts"]) == [target]
        return "AGENT-DEMO-M01 当前可用 12 件。"

    saver = InMemorySaver()
    config = {"configurable": {"thread_id": "paused-inventory"}, "recursion_limit": 32}
    plan = AsyncMock(return_value=Plan(calls=[Candidate(operation=operation)]))
    report = AsyncMock(return_value=False)
    verify = AsyncMock()
    old = build_graph(
        plan=plan, read=no_evidence_before_fix, answer=answer,
        report_fault=report, verify_recovery=verify, saver=saver,
    )
    paused = await old.ainvoke({"message": "查询AGENT-DEMO-M01的库存"}, config)
    assert paused["__interrupt__"]

    fixed = build_graph(
        plan=plan, read=work.execute_child, answer=answer,
        report_fault=report, verify_recovery=verify, saver=saver,
    )
    resumed = await fixed.ainvoke(Command(resume="retry"), config)
    assert resumed["response"] == "AGENT-DEMO-M01 当前可用 12 件。"
    execute.assert_awaited_once()
    plan.assert_awaited_once()
    verify.assert_awaited_once_with(1)


def test_collection_preview_keeps_its_page_metadata_and_whole_records():
    rows = _unrelated_materials()
    facts, window = fit_query_evidence(
        {"data": rows, "meta": {"total": 500, "page": 1}}, "查看原辅料库存总表"
    )
    result = json.loads(facts)
    assert len(facts) <= MAX_QUERY_EVIDENCE_CHARS
    assert result["meta"] == {"total": 500, "page": 1}
    size = len(result["data"])
    assert 0 < size < len(rows) and result["data"] == rows[:size]
    assert window == {
        "source_rows": len(rows), "included_rows": size, "selection": "preview",
    }


@pytest.mark.parametrize(("operation", "data", "coverage"), [
    (
        "procurement.list_suppliers",
        {"data": [{"name": "样本"}], "meta": {"total": 37, "page": 1, "page_size": 1}},
        dict(rows_returned=1, rows_presented=1, total=37, page=1, page_size=1),
    ),
    (
        "production.list_batches",
        {"data": [], "meta": {"total": 9, "page": 10, "page_size": 1}},
        dict(rows_returned=0, rows_presented=0, total=9, page=10, page_size=1),
    ),
    (
        "warehouse.list_page_records",
        {"records": [], "page": 1, "page_size": 20, "total": None},
        {"rows_returned": 0, "rows_presented": 0, "page": 1, "page_size": 20},
    ),
    (
        "quality.list_deviation_reports",
        {"rows": [{"value": 2}], "total": 2, "page": 1, "page_size": 1},
        dict(rows_returned=1, rows_presented=1, total=2, page=1, page_size=1),
    ),
    (
        "quality.list_documents",
        {"items": [], "total": 0, "page": 1},
        {"rows_returned": 0, "rows_presented": 0, "total": 0, "page": 1},
    ),
    (
        "registration.read_knowledge_article",
        {"content": "资料节选", "offset": 0, "next_offset": 12, "total_characters": 95},
        {"offset": 0, "next_offset": 12, "total_characters": 95},
    ),
    (
        "hr.list_contacts",
        {"data": [], "meta": {"total": 0, "page": 1, "page_size": 20}},
        dict(rows_returned=0, rows_presented=0, total=0, page=1, page_size=20),
    ),
])
async def test_runtime_read_exposes_the_source_and_verified_result_coverage(
    monkeypatch, operation, data, coverage,
):
    spec = worker.query_tool(operation)
    assert spec is not None
    page_key = spec.page_keys[0] if spec.page_keys else None
    work, execute = _query_worker(monkeypatch, operation, data, page_key=page_key)

    evidence = await work.read(Candidate(operation=operation))

    execute.assert_awaited_once()
    assert json.loads(evidence["facts"]) == data
    expected = {"operation": operation, "result_kind": spec.result_kind, **coverage}
    if page_key:
        expected["page_key"] = page_key
    assert evidence["query_source"] == expected


def test_statistics_without_record_pagination_do_not_claim_a_record_total():
    evidence = describe_query_result(
        "sample.statistics", "statistics", None, {"total": 82, "items": ["a"]}, None,
    ).prompt_data()
    assert evidence["rows_returned"] == 1
    assert "total" not in evidence


def test_trimmed_evidence_preserves_coverage_and_resolved_follow_up_identifier():
    record = {"code": "BATCH-A01", "amount": 5}
    data = {
        "data": [*_unrelated_materials(), record],
        "meta": {"total": 1293, "page": 1, "page_size": 200},
        "description": "x" * 9000,
    }
    facts, window = fit_query_evidence(
        data, "那刚才那批呢", resolved_task="查批号 BATCH-A01 的数量",
    )
    source = describe_query_result("sample.records", "records", None, data, window)
    assert json.loads(facts) == {"data": [record]}
    assert source.total == 1293
    assert source.rows_returned == len(data["data"])
    assert source.rows_presented == 1


def _registered_read_queries():
    ensure_agent_tools_registered()
    return [
        spec for spec in tool_registry.list()
        if worker.query_tool(spec.name) is not None
    ]


@pytest.mark.parametrize("spec", _registered_read_queries(), ids=lambda spec: spec.name)
async def test_each_registered_runtime_read_passes_through_the_evidence_contract(
    monkeypatch, spec,
):
    page_key = spec.page_keys[0] if spec.page_keys else None
    tool_data = {
        "items": [{"sample": 1, "password": "mock-secret"}], "page": 1, "total": 2,
    }
    work, execute = _query_worker(monkeypatch, spec.name, tool_data, page_key=page_key)
    evidence = await work.read(Candidate(operation=spec.name))
    assert execute.await_args.kwargs["request"].operation == spec.name
    assert json.loads(evidence["facts"])["items"] == [{"sample": 1, "password": "***"}]
    expected = {
        "operation": spec.name, "result_kind": spec.result_kind,
        "rows_returned": 1, "rows_presented": 1, "total": 2, "page": 1,
    }
    if page_key:
        expected["page_key"] = page_key
    assert evidence["query_source"] == expected


def test_opaque_oversized_content_does_not_retry_unchanged():
    with pytest.raises(RecoverableAgentError, match="tool_result_too_large") as error:
        fit_query_evidence({"content": "x" * MAX_QUERY_EVIDENCE_CHARS}, "查看文档")
    assert not error.value.retryable
