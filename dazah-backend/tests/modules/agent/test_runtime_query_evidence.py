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
from fastapi import HTTPException
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.modules.agent import worker
from app.modules.agent.runtime_context import ReplyContext
from app.modules.agent.runtime_query_evidence import (
    MAX_QUERY_EVIDENCE_CHARS,
    describe_query_result,
    fit_query_evidence,
    parse_query_sources,
    source_with_metrics,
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
        sequence=0, checkpoint={}, impersonated=False, message_id=uuid4(),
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
@pytest.mark.parametrize("successful", [True, False])
async def test_query_reports_lifecycle_with_one_step_id(monkeypatch, successful):
    operation = "warehouse.list_raw_materials"
    work, execute = _query_worker(monkeypatch, operation, [])
    progress = []

    def capture(_db, run, kind, data):
        run.sequence += 1
        if kind == worker.PROGRESS_EVENT:
            progress.append(data)

    monkeypatch.setattr(worker, "record", capture)
    candidate = Candidate(operation=operation)
    if successful:
        await work.execute_child("核对库存", candidate, "1-1")
    else:
        execute.return_value = AgentToolExecuteResponse(
            operation=operation, ok=False, data={"detail": "private supplier error"},
        )
        with pytest.raises(RecoverableAgentError, match="tool_result_invalid"):
            await work.execute_child("核对库存", candidate, "1-1")
    assert [event["step_id"] for event in progress] == ["query-1-1", "query-1-1"]
    assert [event["status"] for event in progress] == [
        "started", "completed" if successful else "failed",
    ]
    assert progress[0]["sequence"] < progress[1]["sequence"]
    assert "private supplier error" not in progress[1]["text"]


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


def _result_page(operation, page, total, records, *, size=2):
    return AgentToolExecuteResponse(
        operation=operation, ok=True,
        data={
            "data": records, "meta": {"page": page, "page_size": size, "total": total},
        },
    )


async def test_scanned_hr_pages_group_records_beyond_first_page(monkeypatch):
    operation = "hr.list_contacts"
    work, execute = _query_worker(monkeypatch, operation, {})
    execute.side_effect = [
        _result_page(operation, 1, 3, [{"department": "甲"}, {"department": "甲"}]),
        _result_page(operation, 2, 3, [{"department": "乙"}]),
    ]
    params = {"page": 1, "page_size": 2, "status": "1"}
    chat_json = AsyncMock(return_value={
        "arguments": params, "read_all_pages": True, "group_by": "department",
    })
    monkeypatch.setattr(worker, "llm_client", SimpleNamespace(chat_json=chat_json))
    monkeypatch.setattr(work.models, "check_access", AsyncMock())
    result = await work.execute_child(
        "统计全部在职飞书联系人，各部门分别有多少条",
        Candidate(
            operation=operation,
            page_key="hr:employee-management:feishu-contacts",
            task="逐页读取授权联系人的部门字段并计数",
        ),
        "1-1",
    )

    facts = json.loads(result["facts"])
    assert facts["group_by"] == "department"
    assert facts["data"] == [
        {"value": "甲", "record_count": 2},
        {"value": "乙", "record_count": 1},
    ]
    assert facts["ungrouped_rows"] == 0
    assert result["query_source"]["coverage"] == {
        "pages_read": 2, "rows_read": 3, "status": "complete",
    }
    requests = [call.kwargs["request"] for call in execute.await_args_list]
    assert [request.params["page"] for request in requests] == [1, 2]
    assert all(request.params["status"] == "1" for request in requests)
    assert requests[1].subject == requests[0].subject
    assert requests[1].execution_context == requests[0].execution_context
    assert "group_by" not in requests[0].params
    assert "read_all_pages" not in requests[0].params
    chat_json.assert_awaited_once()


async def test_scanned_procurement_brings_later_exact_match_into_evidence(monkeypatch):
    operation = "procurement.list_suppliers"
    work, execute = _query_worker(monkeypatch, operation, {})
    large_notes = "供应商记录" * MAX_QUERY_EVIDENCE_CHARS
    target = {"id": "SUP-X01", "name": "示例供应商"}
    execute.side_effect = [
        _result_page(operation, 1, 3, [
            {"id": "SUP-A01", "notes": large_notes},
            {"id": "SUP-A02", "notes": large_notes},
        ]),
        _result_page(operation, 2, 3, [target]),
    ]
    result = await work.read(
        Candidate(operation=operation), message="检查所有页是否有 SUP-X01",
        read_all_pages=True,
    )

    assert execute.await_count == 2
    assert json.loads(result["facts"])["data"] == [target]
    assert result["query_source"]["rows_returned"] == 3
    assert result["query_source"]["rows_presented"] == 1
    assert result["result_window"]["selection"] == "exact_identifiers"
    assert len(result["facts"]) <= MAX_QUERY_EVIDENCE_CHARS


@pytest.mark.parametrize(("total_on_next_page", "next_page_rows"), [
    (4, [{"id": "A01"}, {"id": "A02"}]),
    (4, [{"id": "A02"}, {"id": "A03"}]),
    (5, [{"id": "A03"}, {"id": "A04"}]),
], ids=["duplicate-page", "overlapping-id", "changed-total"])
async def test_scanned_procurement_pages_reject_duplicates_or_scope_drift(
    monkeypatch, total_on_next_page, next_page_rows,
):
    operation = "procurement.list_suppliers"
    work, execute = _query_worker(monkeypatch, operation, {})
    first_page = [{"id": "A01"}, {"id": "A02"}]
    execute.side_effect = [
        _result_page(operation, 1, 4, first_page),
        _result_page(operation, 2, total_on_next_page, next_page_rows),
    ]
    result = await work.read(Candidate(operation=operation), read_all_pages=True)

    assert execute.await_count == 2
    assert json.loads(result["facts"])["data"] == first_page
    assert result["query_source"]["coverage"] == {
        "pages_read": 1, "rows_read": 2, "status": "inconsistent",
    }


async def test_scanned_query_returns_partial_evidence_when_budget_is_used(monkeypatch):
    operation = "procurement.list_suppliers"
    work, execute = _query_worker(monkeypatch, operation, {})
    settings = worker.get_settings()
    monkeypatch.setattr(settings, "AGENT_RUNTIME_MAX_TOOL_CALLS", 1)
    execute.return_value = _result_page(operation, 1, 3, [{"id": 1}, {"id": 2}])

    result = await work.read(Candidate(operation=operation), read_all_pages=True)

    execute.assert_awaited_once()
    assert result["query_source"]["coverage"] == {
        "pages_read": 1, "rows_read": 2, "status": "budget_exhausted", "next_page": 2,
    }
    assert result["query_source"]["total"] == 3


@pytest.mark.parametrize("drift", ["duplicate", "offset", "next_offset"])
async def test_invalid_page_does_not_inflate_group_counts(monkeypatch, drift):
    operation = "hr.list_contacts"
    work, execute = _query_worker(monkeypatch, operation, {})
    first = _result_page(operation, 1, 4, [
        {"id": 1, "department": "甲"}, {"id": 2, "department": "乙"},
    ])
    second = _result_page(operation, 2, 4, [
        {"id": 3, "department": "乙"},
        {"id": 3 if drift == "duplicate" else 4, "department": "乙"},
    ])
    if drift != "duplicate":
        second.data["meta"][drift] = 1
    execute.side_effect = [first, second]
    evidence = await work.read(
        Candidate(operation=operation), read_all_pages=True, group_by="department",
    )
    assert evidence["query_source"]["coverage"]["status"] == "inconsistent"
    groups = json.loads(evidence["facts"])["data"]
    assert sum(row["record_count"] for row in groups) == 2


@pytest.mark.parametrize("metadata", [
    {"total": 0, "has_more": True}, {"total": 7}, {"total": None},
    {"total": 0, "page": None}, {"total": 0, "page": 2},
])
async def test_unverifiable_first_page_is_not_a_completed_scan(monkeypatch, metadata):
    operation = "hr.list_contacts"
    work, execute = _query_worker(monkeypatch, operation, {})
    first = _result_page(operation, 1, 0, [])
    first.data["meta"].update(metadata)
    execute.return_value = first
    evidence = await work.read(Candidate(operation=operation), read_all_pages=True)
    execute.assert_awaited_once()
    source = worker.parse_query_sources([evidence["query_source"]])[0]
    assert source.coverage is not None
    assert source.coverage.status == (
        "unavailable" if None in metadata.values() else "inconsistent"
    )
    assert not source.confirms_no_matching_records


async def test_exact_compare_preserves_later_identifier_after_many_matches(monkeypatch):
    operation = "procurement.list_suppliers"
    work, execute = _query_worker(monkeypatch, operation, {})
    common = [{"id": i, "code": "SUP-A01", "notes": "x" * 1100} for i in range(10)]
    target = {"id": 10, "code": "SUP-B02", "notes": "y" * 1100}
    execute.side_effect = [
        _result_page(operation, 1, 11, common, size=10),
        _result_page(operation, 2, 11, [target], size=10),
    ]
    message = "对比 SUP-A01 与 SUP-B02"
    result = await work.read(
        Candidate(operation=operation), message=message, read_all_pages=True,
    )
    for facts in (result["facts"], fit_query_evidence([*common, target], message)[0]):
        rows = json.loads(facts)
        items = rows["data"] if isinstance(rows, dict) else rows
        assert {row["code"] for row in items} == {"SUP-A01", "SUP-B02"}
        assert len(facts) <= MAX_QUERY_EVIDENCE_CHARS


async def test_scanned_exact_miss_does_not_substitute_unrelated_preview(monkeypatch):
    operation = "procurement.list_suppliers"
    work, execute = _query_worker(monkeypatch, operation, {})
    execute.return_value = _result_page(operation, 1, 1, [{"id": "SUP-A01"}])
    result = await work.read(
        Candidate(operation=operation), message="查找 SUP-X01", read_all_pages=True,
    )
    assert json.loads(result["facts"])["data"] == []
    assert result["result_window"]["selection"] == "exact_identifiers"
    assert result["query_source"]["rows_presented"] == 0


async def test_explicit_later_page_stays_a_single_page(monkeypatch):
    operation = "procurement.list_suppliers"
    work, execute = _query_worker(monkeypatch, operation, {})
    execute.return_value = _result_page(operation, 2, 5, [{"id": 3}, {"id": 4}])
    result = await work.read(
        Candidate(operation=operation, arguments={"page": 2, "page_size": 2}),
        read_all_pages=True,
    )
    execute.assert_awaited_once()
    assert result["query_source"]["page"] == 2
    assert "coverage" not in result["query_source"]


@pytest.mark.parametrize("reported_page,size", [(1, 2), (3, 5), (3, 2)])
async def test_continuation_checks_the_result_page(
    monkeypatch, reported_page, size,
):
    operation = "procurement.list_suppliers"
    work, execute = _query_worker(monkeypatch, operation, {})
    execute.return_value = _result_page(
        operation, reported_page, 11, [{"id": 3}, {"id": 4}], size=size,
    )
    page_key = tool_registry.require(operation).page_keys[0]
    candidate = Candidate(
        operation=operation, arguments={"page": 3, "page_size": 2}, page_key=page_key,
    )
    message = "请查询同一来源第 3 页，每页 2 条，沿用原筛选条件。"
    if (reported_page, size) != (3, 2):
        with pytest.raises(RecoverableAgentError, match="tool_result_invalid"):
            await work.read(candidate, message=message)
    else:
        evidence = await work.read(candidate, message=message)
        assert evidence["query_source"]["page"] == 3
        assert evidence["query_source"]["page_key"] == page_key


async def test_revoked_access_during_scan_cannot_return_partial_evidence(monkeypatch):
    operation = "procurement.list_suppliers"
    work, execute = _query_worker(monkeypatch, operation, {})
    execute.side_effect = [
        _result_page(operation, 1, 3, [{"id": 1}, {"id": 2}]),
        HTTPException(403, "denied"),
    ]

    with pytest.raises(RecoverableAgentError, match="tool_denied"):
        await work.read(Candidate(operation=operation), read_all_pages=True)
    assert execute.await_count == 2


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


async def test_large_production_detail_reaches_reply_with_verified_fields(monkeypatch):
    operation = "production.get_batch"
    data = {
        "notes": "生产备注" * MAX_QUERY_EVIDENCE_CHARS,
        "batch_no": "BATCH-A01",
        "actual_qty": 25,
        "unit": "kg",
    }
    work, execute = _query_worker(monkeypatch, operation, data)
    monkeypatch.setattr(
        worker, "live_identity", AsyncMock(side_effect=lambda _db, run: (
            SimpleNamespace(id=run.user_id), SimpleNamespace(tool_names=[operation]),
        )),
    )
    monkeypatch.setattr(
        work.service.attachment_service, "list_for_session", AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(
        work, "conversation_context", AsyncMock(return_value=ReplyContext(messages=[])),
    )
    monkeypatch.setattr(work.models, "check_access", AsyncMock())
    monkeypatch.setattr(work, "publish_reply_text", AsyncMock())
    reply = "批次 BATCH-A01 的实际产量为 25 kg，部分详情未展示。"

    async def stream_chat(messages, **_kwargs):
        evidence, = json.loads(messages[1]["content"])["evidence"]
        assert len(evidence["facts"]) <= MAX_QUERY_EVIDENCE_CHARS
        assert json.loads(evidence["facts"]) == {
            "batch_no": "BATCH-A01", "actual_qty": 25, "unit": "kg",
        }
        assert evidence["result_window"] == {
            "selection": "partial_fields", "source_fields": 4, "included_fields": 3,
        }
        assert "明确说明字段有省略" in messages[0]["content"]
        yield {"type": "content", "text": reply}

    monkeypatch.setattr(worker, "llm_client", SimpleNamespace(stream_chat=stream_chat))
    report = AsyncMock(return_value=False)
    graph = build_graph(
        plan=AsyncMock(return_value=Plan(calls=[Candidate(operation=operation)])),
        read=work.execute_child, answer=work.reply, report_fault=report,
        verify_recovery=AsyncMock(), saver=InMemorySaver(),
    )
    result = await graph.ainvoke(
        {"message": "汇总最近两个月生产记录，核对批次 BATCH-A01 的产量"},
        {"configurable": {"thread_id": "production-summary"}},
    )

    assert "__interrupt__" not in result
    assert result["response"] == reply
    execute.assert_awaited_once()
    report.assert_not_awaited()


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


async def test_large_stats_keep_coverage_when_request_references_a_code(monkeypatch):
    operation = "production.get_plan_statistics"
    groups = [
        {"workshop": f"车间{i}", "plan_count": 5, "label": "月度数据" * 30}
        for i in range(60)
    ]
    data = {
        "matching_plans": 300,
        "data": groups,
        "meta": {"total": 60, "page": 1, "page_size": 60},
    }
    work, _execute = _query_worker(monkeypatch, operation, data)
    evidence = await work.read(
        Candidate(operation=operation), message="汇总 2026-Q4 各车间生产计划",
    )

    facts = json.loads(evidence["facts"])
    assert facts["matching_plans"] == 300
    displayed = len(facts["data"])
    assert 0 < displayed < 60 and facts["data"] == groups[:displayed]
    assert evidence["query_source"]["total"] == 60
    assert evidence["query_source"]["rows_presented"] == displayed
    assert "不等同于工单数" in evidence["output_hint"]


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
        "production.get_plan_statistics",
        {
            "matching_plans": 480,
            "data": [{"workshop": "A车间", "plan_count": 42}],
            "meta": {"total": 8, "page": 1, "page_size": 1, "has_more": True},
        },
        dict(
            rows_returned=1, rows_presented=1, total=8,
            page=1, page_size=1, has_more=True,
        ),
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
    expected = {
        "operation": operation, "result_kind": spec.result_kind,
        "label": worker.query_progress_label(spec), **coverage,
    }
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
    summaries = {
        "agent.preview_scheduled_reminder_change": {
            "summary": "暂停本人提醒", "display_arguments": {"操作": "暂停"},
        },
        "hr.review_monthly_training": {"missing_count": 1},
        "procurement.review_rejected_office_purchase": {
            "status": "rejected", "item_count": 1,
        },
    }
    summary = summaries.get(spec.name)
    tool_data = {
        "items": [{"sample": 1, "password": "mock-secret"}], "page": 1, "total": 2,
        **(summary or {}),
    }
    work, execute = _query_worker(monkeypatch, spec.name, tool_data, page_key=page_key)
    evidence = await work.read(Candidate(operation=spec.name))
    assert execute.await_args.kwargs["request"].operation == spec.name
    if summary is None:
        assert json.loads(evidence["facts"])["items"] == [
            {"sample": 1, "password": "***"},
        ]
    else:
        assert json.loads(evidence["facts"]) == summary
        assert evidence["result_window"] == {
            "source_rows": 1, "included_rows": 0, "selection": "field_projection",
        }
    expected = {
        "operation": spec.name, "result_kind": spec.result_kind,
        "label": worker.query_progress_label(spec),
        "rows_returned": 1, "rows_presented": 0 if summary is not None else 1,
        "total": 2, "page": 1,
    }
    if summary is not None:
        expected["presentation"] = "field_projection"
    if page_key:
        expected["page_key"] = page_key
    assert evidence["query_source"] == expected


def test_compact_result_that_fits_is_presented_in_full():
    data = {"statistics": {"metrics": [1000] * 1_850}}
    assert len(json.dumps(data)) > MAX_QUERY_EVIDENCE_CHARS
    facts, window = fit_query_evidence(data, "查看统计")

    assert len(facts) <= MAX_QUERY_EVIDENCE_CHARS
    assert json.loads(facts) == data
    assert window is None


def test_time_period_and_quantity_are_not_treated_as_exact_record_codes():
    rows = _unrelated_materials()
    facts, window = fit_query_evidence(rows, "列出 2026-Q4 入库超过 100kg 的物料")
    assert window["selection"] == "preview"
    assert json.loads(facts)[0] == rows[0]


def test_empty_later_page_cannot_prove_empty_result_even_with_zero_total():
    source = describe_query_result(
        "sample.records", "records", None, {"items": [], "page": 4, "total": 0}, None,
    )
    assert not source.confirms_no_matching_records


@pytest.mark.parametrize(
    "data",
    [{"content": "x" * MAX_QUERY_EVIDENCE_CHARS}, "x" * MAX_QUERY_EVIDENCE_CHARS],
    ids=["object", "text"],
)
def test_opaque_oversized_content_is_marked_unavailable(data):
    facts, window = fit_query_evidence(data, "查看文档")

    assert facts == "null"
    assert window == {"selection": "unavailable"}


@pytest.mark.asyncio
async def test_forecast_reply_cites_only_validated_tool_data(monkeypatch):
    operation = "energy.get_electricity_forecast"
    row = {
        "revision": str(uuid4()), "generated_at": "2024-01-03T00:00:00Z",
        "source_digest": "c" * 64, "kind": "forecast", "source": "日用量第6列",
        "version": "daily-mean-v1", "month": "2024-02-01", "through": "2023-12-31",
        "unit": "kWh", "status": "complete", "valid": 3, "expected": 3,
        "basis": [str(uuid4()) for _ in range(3)], "values": {"预测用电量": 290},
    }
    data = {
        "rows": [row], "definitions": {"预测用电量": "三月日均×下月天数"},
        "page": 1, "page_size": 12, "total": 1, "historical": False, "has_more": False,
    }
    work, execute = _query_worker(
        monkeypatch, operation, data, page_key="energy:reports"
    )
    evidence = await work.read(Candidate(operation=operation))
    execute.assert_awaited_once()
    sources = parse_query_sources([source_with_metrics(evidence)])
    assert sources[0].metrics[0].values["预测用电量"] == 290
    assert str(sources[0].metrics[0].revision) == row["revision"]
    row["values"]["预测用电量"] = "凭空估计"
    evidence["facts"] = json.dumps(data)
    assert "metrics" not in source_with_metrics(evidence)
