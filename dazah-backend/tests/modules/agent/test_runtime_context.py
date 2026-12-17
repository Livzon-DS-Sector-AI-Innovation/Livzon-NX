import json
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from dazah_agent_runtime.conversation_context import HistoryEntry
from dazah_agent_runtime.workflow import RecoverableAgentError, build_graph
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from langgraph.checkpoint.memory import InMemorySaver

from app.core import secrets
from app.core.config import get_settings
from app.core.database import get_db
from app.core.llm.exceptions import LLMProviderError
from app.modules.agent import runtime_api, worker
from app.modules.agent import runtime_context as context
from app.modules.agent.models import AgentMessage, AgentSession
from app.modules.agent.repository import AgentRepository
from app.modules.agent.runtime_model_router import RuntimeModelRouter
from app.modules.agent.runtime_models import RuntimeRun
from app.modules.agent.schemas import AgentToolExecuteResponse
from app.platform.identity.deps import require_current_user
from app.platform.identity.models import User


def make_history() -> list[HistoryEntry]:
    return [
        HistoryEntry(str(i), "user" if i % 2 == 0 else "assistant", f"message {i}")
        for i in range(18)
    ]


@pytest.fixture
def summary_storage(monkeypatch):
    store: dict[str, str] = {}
    settings = get_settings().model_copy(
        update={"ENCRYPTION_KEY": Fernet.generate_key().decode()}
    )
    monkeypatch.setattr(context, "get_settings", lambda: settings)
    monkeypatch.setattr(secrets, "get_settings", lambda: settings)

    async def get(key):
        return store.get(key)

    async def set_value(key, value, *, ex):
        assert ex == context.CACHE_TTL_SECONDS
        store[key] = value

    monkeypatch.setattr(context.redis_client, "get", get)
    monkeypatch.setattr(context.redis_client, "set", set_value)
    return store


@pytest.mark.asyncio
async def test_summary_is_reused_and_extended_only_for_matching_source_and_scope(
    summary_storage, monkeypatch
):
    history = make_history()
    history[0] = replace(history[0], content="登记代号为 CTX-A-771")
    first_call = None

    async def summarize(messages, **kwargs):
        nonlocal first_call
        payload = json.loads(messages[1]["content"])
        if first_call is None:
            first_call = payload
        return "synthetic prior context"

    model = AsyncMock(side_effect=summarize)
    monkeypatch.setattr(context, "llm_client", SimpleNamespace(chat=model))
    access = AsyncMock()
    scope = context.ContextScope("tenant-a", uuid4(), uuid4(), 4, 2, False)
    built = await context.prepare_reply_context(history, scope, check_access=access)
    assert built.cache_state == "built"
    selection = model.await_args.kwargs["model_selection"]
    assert selection.should_redact and not selection.internal_only
    assert built.compressed_count == 8
    assert built.messages[0]["content"] == "message 8"
    assert first_call["conversation"][0]["content"] == "登记代号为 CTX-A-771"
    assert built.references == ["代号：CTX-A-771"]
    assert summary_storage[scope.cache_key].startswith(secrets.ENCRYPTED_SECRET_PREFIX)
    assert built.summary not in summary_storage[scope.cache_key]

    one_more = history + [HistoryEntry("18", "user", "another turn")]
    cached = await context.prepare_reply_context(one_more, scope, check_access=access)
    assert cached.cache_state == "hit"
    assert cached.summary == built.summary
    assert cached.references == built.references
    model.assert_awaited_once()
    longer = history + [HistoryEntry(str(i), "user", str(i)) for i in range(18, 24)]
    extended = await context.prepare_reply_context(longer, scope, check_access=access)
    assert extended.cache_state == "extended"
    sent = json.loads(model.await_args.args[0][1]["content"])
    assert sent["earlier_summary"] == built.summary
    assert sent["conversation"][0]["content"] == "message 8"

    original = summary_storage[scope.cache_key]
    for distinct in (
        replace(scope, user_id=uuid4()), replace(scope, tenant_id="tenant-b"),
        replace(scope, grant_version=5), replace(scope, session_version=3),
        replace(scope, session_id=uuid4()), replace(scope, impersonated=True),
    ):
        assert distinct.cache_key != scope.cache_key
        summary_storage[distinct.cache_key] = original
        assert await context.read_summary(distinct) is None

    changed = [replace(longer[0], content="corrected history"), *longer[1:]]
    rebuilt = await context.prepare_reply_context(changed, scope, check_access=access)
    assert rebuilt.cache_state == "built"
    sent_after_edit = json.loads(model.await_args.args[0][1]["content"])
    assert sent_after_edit["earlier_summary"] == ""


@pytest.mark.asyncio
async def test_context_provider_failure_and_revoke_do_not_create_a_cache(
    summary_storage, monkeypatch
):
    scope = context.ContextScope("tenant-a", uuid4(), uuid4(), 4, 2, False)
    model = AsyncMock(side_effect=LLMProviderError("test unavailable"))
    monkeypatch.setattr(context, "llm_client", SimpleNamespace(chat=model))
    result = await context.prepare_reply_context(
        make_history(), scope, check_access=AsyncMock()
    )
    assert result.cache_state == "fallback"
    assert result.messages[-1]["content"] == "message 17"
    assert summary_storage == {}

    model.side_effect = None
    model.return_value = "outdated reply"
    recheck = AsyncMock(side_effect=[None, RecoverableAgentError("grant_changed")])
    with pytest.raises(RecoverableAgentError, match="grant_changed"):
        await context.prepare_reply_context(make_history(), scope, check_access=recheck)
    assert summary_storage == {}


@pytest.mark.parametrize(("question", "operation"), [
    ("刚才查了多少条？", None),
    ("帮我查看AI创新部有哪些人", "hr.list_contacts"),
    ("一共有多少个部门", "hr.list_contact_departments"),
    ("下一页还有哪些批次", "production.list_batches"),
    ("工作日上午 9 点", None),
])
async def test_runtime_follow_up_uses_same_history_for_planning_and_reply(
    monkeypatch, summary_storage, question, operation,
):
    work = worker.Work(uuid4(), 1)
    user = SimpleNamespace(id=uuid4(), grant_version=4, session_version=2, role="user")
    run = SimpleNamespace(
        id=work.run_id, session_id=uuid4(), message_id=uuid4(), tenant_id="tenant-a",
        session_version=2, impersonated=False, status="running", fence=1, sequence=0,
        lease_until=worker.utcnow() + timedelta(minutes=1), tool_calls=0, checkpoint={},
    )
    database = SimpleNamespace(get=AsyncMock(return_value=run))

    @asynccontextmanager
    async def db_context():
        yield database

    database.begin = db_context
    monkeypatch.setattr(worker, "async_session_factory", db_context)
    monkeypatch.setattr(worker, "locked_lease", AsyncMock(return_value=run))
    monkeypatch.setattr(worker, "live_user", AsyncMock(return_value=user))
    scope = SimpleNamespace(tool_names=[operation] if operation else [])
    monkeypatch.setattr(worker, "live_identity", AsyncMock(return_value=(user, scope)))
    monkeypatch.setattr(worker, "record", Mock())
    monkeypatch.setattr(
        work.service.repo, "get_session",
        AsyncMock(return_value=SimpleNamespace(user_id=user.id)),
    )
    previous_turn = [
        {"role": "user", "content": "飞书联系人有哪些数据"},
        {
            "role": "assistant",
            "content": (
                "来源 hr.list_contacts，共 825 条。"
                "已显示第 1 页的 20 条，均为 101一车间。"
            ),
        },
    ]
    count_departments = operation == "hr.list_contact_departments"
    next_batch_page = operation == "production.list_batches"
    confirmed_schedule = question == "工作日上午 9 点"
    if count_departments:
        previous_turn.extend([
            {"role": "user", "content": "AI创新部有哪些人"},
            {"role": "assistant", "content": (
                "飞书联系人 hr.list_contacts 查到 AI创新部有 4 人。"
                "员工档案 hr.list_employees 对照查询为 0 条。"
            )},
        ])
    if next_batch_page:
        previous_turn = [
            {"role": "user", "content": "看看生产批次"},
            {"role": "assistant", "content": "已展示第 1 页的批次。"},
        ]
    if confirmed_schedule:
        previous_turn = [
            {"role": "user", "content": "请给我一条例行检查的提醒安排建议。"},
            {
                "role": "assistant",
                "content": "本人定时触发记录为 0 条。你希望在哪些天、几点提醒？",
            },
        ]
    older = [] if operation or confirmed_schedule else make_history()[:14]
    if older:
        older[0] = replace(older[0], content="登记代号为 CTX-A-771")
    prior_operation = (
        "production.list_batches" if next_batch_page else "hr.list_contacts"
    )
    if confirmed_schedule:
        prior_operation = "agent.list_scheduled_triggers"
    prior_spec = worker.query_tool(prior_operation)
    assert prior_spec is not None
    page_key = prior_spec.page_keys[0] if prior_spec.page_keys else None
    prior_source = {
        "operation": prior_operation, "result_kind": "records", "total": 825,
        "page_key": page_key, "page": 1, "rows_returned": 20, "rows_presented": 20,
    }
    if confirmed_schedule:
        prior_source = {
            "operation": prior_operation, "result_kind": "records", "total": 0,
            "page": 1, "rows_returned": 0, "rows_presented": 0,
        }
    prior_sources = [
        prior_source,
        {**prior_source, "page_key": "synthetic:revoked-page", "total": 404},
        {"operation": "warehouse.list_raw_materials", "result_kind": "records"},
    ]
    rows = [(uuid4(), entry.role, entry.content, None) for entry in older] + [
        (
            uuid4(), item["role"], item["content"],
            prior_sources if index == len(previous_turn) - 1 else None,
        )
        for index, item in enumerate(previous_turn)
    ]
    history = AsyncMock(return_value=rows)
    monkeypatch.setattr(work.service.repo, "list_runtime_history", history)
    monkeypatch.setattr(
        work.service.attachment_service, "list_for_session", AsyncMock(return_value=[]),
    )
    operations = {
        "hr.list_contacts": "查询飞书联系人",
        "hr.list_employees": "查询员工档案",
        "hr.list_departments": "查询人事部门目录",
        "hr.list_contact_departments": "统计飞书联系人部门",
        "production.list_batches": "查询生产批次",
    }
    if confirmed_schedule:
        operations = {prior_operation: "查询自动化定时触发"}
    page_keys = [page_key] if page_key else []
    view = SimpleNamespace(tools=[
        SimpleNamespace(
            operation=name, summary=label, state="available", page_keys=page_keys,
            permission_sources=[SimpleNamespace(page_key=key) for key in page_keys],
        )
        for name, label in operations.items()
    ])
    monkeypatch.setattr(
        worker.AgentCapabilityViewService, "view", AsyncMock(return_value=view),
    )
    monkeypatch.setattr(worker.AgentAccessScopeService, "get_current_scope", AsyncMock(
        return_value=SimpleNamespace(tool_names=list(operations)),
    ))
    monkeypatch.setattr(worker.PagePermissionService, "effective_grants", AsyncMock(
        return_value=[
            SimpleNamespace(page_key=key, permissions=["query"]) for key in page_keys
        ],
    ))
    monkeypatch.setattr(worker, "reuse_experience", AsyncMock(return_value=[]))
    work.models = RuntimeModelRouter(
        {}, work.check_context_access, work.record_model_event,
    )
    summarize = AsyncMock(return_value="早期对话摘要")
    monkeypatch.setattr(context, "llm_client", SimpleNamespace(chat=summarize))
    if next_batch_page:
        arguments = {"page": 2}
        task = "用生产批次的数据源和范围读取第 2 页"
        result_data = {
            "data": [{"batch": "BATCH-A02"}],
            "meta": {"page": 2, "page_size": 20, "total": 825},
        }
        result = "第 2 页查到了批次 BATCH-A02。"
    elif count_departments:
        arguments = {}
        task = "统计飞书联系人全体可见记录中的不同部门数"
        result_data = {
            "data": [{"department": "AI创新部", "contact_count": 4}],
            "meta": {"page": 1, "page_size": 1, "total": 3},
        }
        result = "飞书联系人中共有 3 个有联系人的部门。"
    else:
        arguments = {"department": "AI创新部"}
        task = "查询飞书联系人中部门为 AI创新部 的人员"
        result_data = {"data": [{"name": "示例联系人"}]}
        result = (
            "飞书联系人中，AI创新部有示例联系人。"
            if operation else "刚才查到 825 条飞书联系人。"
        )
    if confirmed_schedule:
        result = "建议在每个工作日上午 9 点提醒你做例行检查。"
    tool = AsyncMock(return_value=AgentToolExecuteResponse(
        ok=True, operation=operation or "unused", data=result_data,
    ))
    monkeypatch.setattr(work.service, "execute_tool", tool)

    def assert_conversation(payload):
        assert payload["request"] == question
        assert payload["recent_conversation"][-len(previous_turn):] == previous_turn
        assert payload["verified_query_history"] == [
            {"messages_ago": 1, "sources": [prior_source]},
        ]
        if older:
            assert payload["earlier_conversation_summary"] == "早期对话摘要"
            assert payload["earlier_exact_references"] == ["代号：CTX-A-771"]
        else:
            assert "earlier_conversation_summary" not in payload

    async def chat_json(messages, **kwargs):
        payload = json.loads(messages[-1]["content"])
        assert payload["request"] == question
        if kwargs["expected_keys"] == ["calls"]:
            assert_conversation(payload)
            choices = payload["available_queries"]
            available = {item["operation"]: item for item in choices}
            assert set(available) == set(operations)
            if confirmed_schedule:
                assert "补齐上一轮所问的条件" in messages[0]["content"]
            if count_departments:
                assert "meta.total" in available[operation]["output_hint"]
                assert "只作对照" in messages[0]["content"]
            calls = [{"operation": operation, "task": task}] if operation else []
            return {"calls": calls}
        assert operation
        assert payload["assigned_tool"] == operation
        assert payload["task"] == task
        return {"arguments": arguments}

    async def stream_chat(messages, *, model_selection, **kwargs):
        await model_selection.on_selected("fake-model")
        payload = json.loads(messages[-1]["content"])
        assert_conversation(payload)
        if operation:
            evidence, = payload["evidence"]
            assert evidence["operation"] == operation
            assert json.loads(evidence["facts"]) == result_data
            assert evidence["query_source"]["operation"] == operation
            if next_batch_page:
                assert evidence["query_source"]["page"] == 2
        else:
            assert payload["evidence"] == []
        if confirmed_schedule:
            assert "继续完成原请求" in messages[0]["content"]
            assert payload["request"] == "工作日上午 9 点"
            assert "指定了提醒时间和重复规则时沿用这些条件" in messages[0]["content"]
        yield {"type": "content", "text": result}

    monkeypatch.setattr(
        worker,
        "llm_client",
        SimpleNamespace(chat_json=chat_json, stream_chat=stream_chat),
    )
    graph = build_graph(
        plan=work.plan, read=work.execute_child, answer=work.reply,
        report_fault=work.report_fault, verify_recovery=work.verify_graph_recovery,
        saver=InMemorySaver(),
    )
    state = await graph.ainvoke(
        {"message": question}, {"configurable": {"thread_id": str(run.id)}}
    )

    assert state["response"] == result
    history.assert_awaited_once_with(
        database, session_id=run.session_id, user_id=user.id,
        grant_version=user.grant_version, exclude_id=run.message_id,
        limit=96, entry_chars=2000, tenant_id=run.tenant_id,
    )
    if operation:
        summarize.assert_not_awaited()
        tool.assert_awaited_once()
        request = tool.await_args.kwargs["request"]
        assert request.operation == operation
        assert request.params == arguments
    else:
        assert summarize.await_count == (1 if older else 0)
        tool.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("granted_at_enqueue, granted_at_reply", [
    (True, True), (False, False), (True, False),
])
async def test_web_page_snapshot_reaches_only_the_authorized_turn(
    monkeypatch, granted_at_enqueue, granted_at_reply,
):
    user = User(id=uuid4(), name="示例用户", tenant_key="local", grant_version=3,
                session_version=1)
    session = SimpleNamespace(id=uuid4(), user_id=user.id)
    database = SimpleNamespace(
        # Existing request, open run count, then no enrolled personal memory.
        execute=AsyncMock(), scalar=AsyncMock(side_effect=[None, 0, None]), add=Mock(),
        flush=AsyncMock(), commit=AsyncMock(),
    )

    async def refresh(run):
        run.id = uuid4()
        run.version = 0
        run.tool_calls = 0
        run.created_at = run.updated_at = datetime.now(UTC)

    @asynccontextmanager
    async def db_context():
        yield database

    database.refresh = refresh
    database.begin = db_context
    scope = SimpleNamespace(tool_names=[])
    grant = SimpleNamespace(page_key="purchasing:supplier", permissions=["query"])
    grants = AsyncMock(return_value=[grant] if granted_at_enqueue else [])
    monkeypatch.setattr(worker.PagePermissionService, "effective_grants", grants)
    monkeypatch.setattr(
        worker.AgentAccessScopeService, "get_current_scope",
        AsyncMock(return_value=scope),
    )
    monkeypatch.setattr(
        AgentRepository, "create_session", AsyncMock(return_value=session),
    )
    monkeypatch.setattr(AgentRepository, "get_session", AsyncMock(return_value=session))
    for method in ("list_messages", "list_runtime_history"):
        monkeypatch.setattr(AgentRepository, method, AsyncMock(return_value=[]))
    add_message = AsyncMock(side_effect=lambda *args, **kwargs: SimpleNamespace(
        id=uuid4(), content=kwargs["content"], created_at=datetime.now(UTC),
        message_metadata=kwargs["metadata"],
    ))
    monkeypatch.setattr(AgentRepository, "add_message", add_message)
    attachment_service = type(worker.AgentService(get_settings()).attachment_service)
    monkeypatch.setattr(
        attachment_service, "list_for_session", AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(runtime_api, "wake_worker", AsyncMock())

    snapshot = {
        "text": "供应商 | 状态\nS-01 | 待审核",
        "charts": [{"title": "到货量", "data": "吨：1月=42", "truncated": False}],
        "truncated": False,
    }
    hint = {
        "route_path": "/purchasing/supplier",
        "filters": {"page": "2"},
    }
    question = "统计本页到货量并新增供应商"
    app = FastAPI()
    app.include_router(runtime_api.router)
    app.dependency_overrides.update({
        get_db: lambda: database, require_current_user: lambda: user,
    })
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test",
    ) as client:
        write_response = await client.post(
            "/runs", headers={"Idempotency-Key": str(uuid4())}, json={
                "message": question, "context": {"page_context": hint},
                "replenishment": {
                    "strategy": "conservative", "material_code": "M-01",
                    "department": "示例部门", "unit_price": "1",
                },
            },
        )
        assert write_response.status_code == 422
        assert write_response.json()["detail"] == "共享页面时仅支持数据读取"
        response = await client.post(
            "/runs", headers={"Idempotency-Key": str(uuid4())}, json={
                "message": question,
                "context": {"page_context": {**hint, "snapshot": snapshot}},
            },
        )
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "queued"
    assert "checkpoint" not in response.json()
    run = next(call.args[0] for call in database.add.call_args_list
               if isinstance(call.args[0], RuntimeRun))
    assert ("page_context" in run.checkpoint) == granted_at_enqueue
    assert run.checkpoint["page_read_only"] is True
    assert "S-01" not in json.dumps(add_message.await_args.kwargs["metadata"])
    if granted_at_enqueue:
        assert run.checkpoint["page_context"]["snapshot"] == snapshot

    grants.return_value = [grant] if granted_at_reply else []
    work = worker.Work(run.id, 1)
    monkeypatch.setattr(worker, "async_session_factory", db_context)
    monkeypatch.setattr(worker, "locked_lease", AsyncMock(return_value=run))
    monkeypatch.setattr(worker, "live_user", AsyncMock(return_value=user))
    monkeypatch.setattr(worker, "live_identity", AsyncMock(return_value=(user, scope)))
    monkeypatch.setattr(worker.AgentCapabilityViewService, "view", AsyncMock(
        return_value=SimpleNamespace(tools=[]),
    ))

    def check_prompt(messages, *, require_read_only_instruction=True):
        payload = json.loads(messages[-1]["content"])
        assert payload["request"] == question
        if require_read_only_instruction:
            assert "此轮在共享页面只读模式" in messages[0]["content"]
        if granted_at_reply:
            page_context = payload["current_page"]
            assert page_context["page_name"] == "供应商管理"
            assert page_context["route_path"] == hint["route_path"]
            assert page_context["filters"] == hint["filters"]
            assert page_context["snapshot"] == snapshot
        else:
            assert "current_page" not in payload

    async def plan(messages, **kwargs):
        if kwargs["expected_keys"] == ["action", "gap"]:
            check_prompt(messages, require_read_only_instruction=False)
            return {"action": "answer", "gap": "none"}
        check_prompt(messages)
        assert json.loads(messages[-1]["content"])["confirmed_writes"] == []
        return {"calls": [], "write": {"operation": "test.write", "arguments": {}}}

    async def answer(messages, **kwargs):
        check_prompt(messages)
        content = (
            "页面上显示 S-01，一月到货量为 42 吨。请在业务页面新增供应商。"
            if granted_at_reply else "没有当前页面资料。"
        )
        yield {"type": "content", "text": content}

    monkeypatch.setattr(
        worker, "llm_client", SimpleNamespace(chat_json=plan, stream_chat=answer),
    )
    result_plan = await work.plan(question)
    assert not result_plan.calls
    assert result_plan.write is None
    steps = {
        event.data["step_id"]: event.data["text"]
        for call in database.add.call_args_list
        if isinstance(event := call.args[0], worker.RuntimeEvent)
        and event.kind == "agent_progress"
    }
    assert "权限" in steps["access"]
    assert ("page" in steps) == granted_at_reply
    if granted_at_reply:
        assert "页面" in steps["page"] and "筛选" in steps["page"]
        assert "S-01" not in str(steps) and "42" not in str(steps)
        assert "共享页面" in steps["plan"]
    review = await work.review_evidence(question, {
        "evidence": [], "attempts": [], "pending": [], "remaining": 0, "checks": {},
    })
    assert review.action == "answer"
    result = await work.reply(question, [])
    assert ("S-01" in result) == granted_at_reply
    await worker.complete(database, run, user, result)
    assert "page_context" not in run.checkpoint


@pytest.mark.asyncio
async def test_runtime_history_reads_only_current_owner_and_grant(db_session):
    owner = User(name="Context owner")
    peer = User(name="Context peer")
    db_session.add_all([owner, peer])
    await db_session.flush()
    session = AgentSession(user_id=owner.id)
    db_session.add(session)
    await db_session.flush()
    current = AgentMessage(
        session_id=session.id,
        role="user",
        content="current",
        message_metadata={"grant_version": 2},
    )
    eligible = [
        AgentMessage(
            session_id=session.id, role=role, content=text, message_metadata=metadata
        )
        for role, text, metadata in (
            ("user", "old grant", {"grant_version": 1}),
            ("tool", "tool data", {"grant_version": 2}),
            ("assistant", "unknown old source", {}),
            (
                "assistant", "foreign metric",
                {"grant_version": 2, "metric_tenant": "foreign"},
            ),
            ("user", "current history", {"grant_version": 2}),
        )
    ]
    db_session.add_all([*eligible, current])
    await db_session.flush()
    repo = AgentRepository()
    for user_id, version, expected in (
        (owner.id, 2, ["current history"]),
        (peer.id, 2, []),
        (owner.id, 3, []),
    ):
        history = await repo.list_runtime_history(
            db_session, session_id=session.id, user_id=user_id, grant_version=version,
            exclude_id=current.id, limit=96, entry_chars=2000,
        )
        assert [text for _, _, text, _ in history] == expected

    current.created_at = datetime.now(UTC) + timedelta(seconds=2)
    clarification = AgentMessage(
        session_id=session.id, role="assistant", content="三个补货方案",
        created_at=current.created_at - timedelta(seconds=1),
        message_metadata={
            "grant_version": 2,
            "clarification": {"options": []},
            "query_sources": [
                {"operation": "hr.list_contacts", "result_kind": "records"},
            ],
        },
    )
    db_session.add(clarification)
    await db_session.flush()
    for user_id, version, expected in (
        (owner.id, 2, ["current history", "三个补货方案"]),
        (peer.id, 2, []),
        (owner.id, 1, ["old grant"]),
    ):
        history = await repo.list_runtime_history(
            db_session, session_id=session.id, user_id=user_id, grant_version=version,
            exclude_id=current.id, limit=2, entry_chars=2000,
        )
        assert [text for _, _, text, _ in history] == expected
        if user_id == owner.id and version == 2:
            assert history[-1][3] == clarification.message_metadata["query_sources"]
        else:
            assert all(sources is None for _, _, _, sources in history)
