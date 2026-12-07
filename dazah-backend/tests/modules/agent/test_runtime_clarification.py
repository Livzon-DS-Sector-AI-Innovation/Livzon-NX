import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.modules.agent import worker
from app.modules.agent.runtime_clarification import (
    CLARIFICATION_MARKER,
    clarification_reply,
)
from app.modules.agent.runtime_context import ReplyContext
from app.modules.agent.runtime_query_evidence import QuerySource

OPTIONS = [
    {"title": "保守补货", "description": "先补安全库存"},
    {"title": "均衡补货", "description": "按采购周期补货"},
    {"title": "集中补货", "description": "覆盖较长需求周期"},
]
SUMMARY = "补货范围会影响采购数量，请选择补货策略。"


def recommendation_reply(options: list[dict[str, str]]) -> str:
    return (
        f"{SUMMARY}\n\n{CLARIFICATION_MARKER}\n"
        + json.dumps({"options": options}, ensure_ascii=False)
        + "\n```"
    )


@pytest.mark.parametrize("options", [
    OPTIONS[:2],
    [*OPTIONS[:2], OPTIONS[0]],
    [*OPTIONS[:2], {"title": "集中补货", "description": " "}],
])
def test_invalid_recommendations_leave_a_readable_reply(options):
    assert clarification_reply(recommendation_reply(options)) == (SUMMARY, None)


def test_plain_reply_is_unchanged():
    assert clarification_reply("库存记录已核对。") == ("库存记录已核对。", None)


@pytest.mark.parametrize("query_only", [False, True])
async def test_stream_hides_recommendation_json_and_completion_persists_options(
    monkeypatch, query_only,
):
    work = worker.Work(uuid4(), 1)
    session_id = uuid4()
    run = SimpleNamespace(
        id=work.run_id, session_id=session_id, message_id=uuid4(), impersonated=False,
        tenant_id="test", checkpoint={},
    )
    user = SimpleNamespace(id=uuid4(), grant_version=2, session_version=2)
    database = Mock()

    @asynccontextmanager
    async def db_context():
        yield database

    database.begin = db_context
    monkeypatch.setattr(worker, "async_session_factory", db_context)
    monkeypatch.setattr(worker, "locked_lease", AsyncMock(return_value=run))
    monkeypatch.setattr(worker, "live_user", AsyncMock(return_value=user))
    scope = SimpleNamespace(
        tool_names=["hr.review_monthly_training"] if query_only else []
    )
    monkeypatch.setattr(
        worker, "live_identity",
        AsyncMock(return_value=(user, scope)),
    )
    monkeypatch.setattr(work, "check_context_access", AsyncMock())
    monkeypatch.setattr(work.models, "check_access", AsyncMock())
    monkeypatch.setattr(
        work.service.repo, "list_runtime_history", AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(
        work.service.attachment_service, "list_for_session", AsyncMock(return_value=[]),
    )
    publish = AsyncMock()
    monkeypatch.setattr(work, "publish_reply_text", publish)

    async def answer(messages, **kwargs):
        assert "三个切实可行" in messages[0]["content"]
        prompt = json.loads(messages[-1]["content"])
        assert prompt["request"] == "帮我补货"
        if query_only:
            assert prompt["unavailable_business_actions"] == [
                "补录指定部门月度培训跟踪缺项",
            ]
        else:
            assert "unavailable_business_actions" not in prompt
        assert kwargs["require_complete"] is True
        raw = recommendation_reply(OPTIONS)
        cut = len(SUMMARY) + 7
        yield {"type": "content", "text": raw[:cut]}
        yield {"type": "content", "text": raw[cut:cut + 7]}
        yield {"type": "content", "text": raw[cut + 7:]}

    monkeypatch.setattr(worker, "llm_client", SimpleNamespace(stream_chat=answer))
    raw = await work.reply("帮我补货", [])
    assert raw == recommendation_reply(OPTIONS)
    publish.assert_awaited_once_with(SUMMARY + "\n\n")

    saved = AsyncMock(side_effect=lambda *args, **kwargs: SimpleNamespace(
        id=uuid4(), created_at=datetime.now(UTC), content=kwargs["content"],
        message_metadata=kwargs["metadata"],
    ))
    monkeypatch.setattr(worker, "AgentService", Mock(
        return_value=SimpleNamespace(repo=SimpleNamespace(add_message=saved)),
    ))
    monkeypatch.setattr(worker, "record", Mock())
    summary, clarification = clarification_reply(raw)
    source = QuerySource(
        operation="warehouse.list_raw_materials", result_kind="records",
    )
    await worker.complete(
        database, run, user, summary, clarification=clarification,
        query_sources=[source],
    )

    assert run.result["message"]["metadata"]["clarification"] == {
        "summary": SUMMARY, "options": OPTIONS,
    }
    assert run.result["message"]["metadata"]["query_sources"] == [
        {"operation": "warehouse.list_raw_materials", "result_kind": "records"},
    ]
    assert "2. 均衡补货：按采购周期补货" in run.result["message"]["content"]
    assert CLARIFICATION_MARKER not in run.result["message"]["content"]
    assert run.status == "completed"


async def test_planner_receives_current_request_and_authorized_clarification(
    monkeypatch,
):
    model = AsyncMock(return_value={"calls": []})
    monkeypatch.setattr(worker, "llm_client", SimpleNamespace(chat_json=model))
    history = [
        {"role": "user", "content": "核对库存不足的原材料"},
        {"role": "assistant", "content": f"{SUMMARY}\n1. 保守补货：先补安全库存"},
    ]
    await worker.Work(uuid4(), 1)._build_plan(
        "只看一号仓", [], worker.ModelSelection(None, AsyncMock()),
        context=ReplyContext(history),
    )
    messages = model.await_args.args[0]
    assert "且没有要求确认后执行时，保持只读" in messages[0]["content"]
    prompt = json.loads(messages[-1]["content"])
    assert prompt["request"] == "只看一号仓"
    assert prompt["recent_conversation"] == history
