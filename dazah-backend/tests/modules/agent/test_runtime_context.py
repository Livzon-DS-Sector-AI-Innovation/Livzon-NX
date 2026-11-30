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
from langgraph.checkpoint.memory import InMemorySaver

from app.core import secrets
from app.core.config import get_settings
from app.core.llm.exceptions import LLMProviderError
from app.modules.agent import runtime_context as context
from app.modules.agent import worker
from app.modules.agent.models import AgentMessage, AgentSession
from app.modules.agent.repository import AgentRepository
from app.modules.agent.runtime_model_router import RuntimeModelRouter
from app.modules.agent.schemas import AgentToolExecuteResponse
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
])
async def test_runtime_follow_up_uses_same_history_for_planning_and_reply(
    monkeypatch, summary_storage, question, operation,
):
    work = worker.Work(uuid4(), 1)
    user = SimpleNamespace(id=uuid4(), grant_version=4, session_version=2, role="user")
    run = SimpleNamespace(
        id=work.run_id, session_id=uuid4(), message_id=uuid4(), tenant_id="tenant-a",
        session_version=2, impersonated=False, status="running", fence=1,
        lease_until=worker.utcnow() + timedelta(minutes=1), tool_calls=0,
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
    older = [] if operation else make_history()[:14]
    if older:
        older[0] = replace(older[0], content="登记代号为 CTX-A-771")
    prior_operation = (
        "production.list_batches" if next_batch_page else "hr.list_contacts"
    )
    prior_spec = worker.query_tool(prior_operation)
    assert prior_spec is not None
    page_key = prior_spec.page_keys[0]
    prior_source = {
        "operation": prior_operation, "result_kind": "records", "total": 825,
        "page_key": page_key, "page": 1, "rows_returned": 20, "rows_presented": 20,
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
    view = SimpleNamespace(tools=[
        SimpleNamespace(
            operation=name, summary=label, state="available", page_keys=[page_key],
            permission_sources=[SimpleNamespace(page_key=page_key)],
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
        return_value=[SimpleNamespace(page_key=page_key, permissions=["query"])],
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
        limit=96, entry_chars=2000,
    )
    if operation:
        summarize.assert_not_awaited()
        tool.assert_awaited_once()
        request = tool.await_args.kwargs["request"]
        assert request.operation == operation
        assert request.params == arguments
    else:
        summarize.assert_awaited_once()
        tool.assert_not_awaited()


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
