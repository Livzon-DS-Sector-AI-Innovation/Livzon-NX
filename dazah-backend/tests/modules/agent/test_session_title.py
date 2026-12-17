from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.core.llm import (
    LLMConfigError,
    LLMOutputError,
    LLMProviderError,
    LLMRateLimitError,
)
from app.modules.agent import api, session_title
from app.modules.agent.models import AgentMessage
from app.modules.agent.repository import AgentRepository
from app.platform.identity.deps import require_current_user
from app.platform.identity.models import User


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("problem", "status"),
    [
        (LLMConfigError("config"), 503),
        (LLMRateLimitError("limited"), 429),
        (LLMOutputError("invalid"), 502),
        (LLMProviderError("timeout", status_code=504), 504),
        (LLMProviderError("unavailable"), 502),
        (TimeoutError("deadline"), 504),
        ("超长标题" * 15, 502),
        ("第一行\n第二行", 502),
        ("标题带有13800000000", 502),
    ],
)
async def test_title_errors_are_bounded_and_safe(monkeypatch, problem, status):
    chat = AsyncMock()
    if isinstance(problem, Exception):
        chat.side_effect = problem
    else:
        chat.return_value = problem
    monkeypatch.setattr(session_title, "llm_client", SimpleNamespace(chat=chat))
    with pytest.raises(HTTPException) as caught:
        await session_title.generate_title("[]")
    assert caught.value.status_code == status
    assert str(problem) not in caught.value.detail
    chat.assert_awaited_once()


def test_opening_preserves_long_chinese_question_and_masks_embedded_identifier():
    question = "请帮我汇总本月各生产车间的物料领取情况并分析异常波动原因"
    identifier = "a1b2c3d4" * 4
    message = AgentMessage(
        role="user",
        content=f"{question}，关联{identifier}记录",
        message_metadata={"grant_version": 2},
    )
    sample = session_title.opening_text([message], 2)
    assert question in sample and identifier not in sample


def test_opening_does_not_skip_to_another_topic_after_grant_change():
    def message(text, version):
        return AgentMessage(
            role="user", content=text, message_metadata={"grant_version": version}
        )

    messages = [message("开场", 2), message("越权数据", 1), message("后续话题", 2)]
    sample = session_title.opening_text(messages, 2)
    assert "开场" in sample and "越权数据" not in sample and "后续话题" not in sample
    with pytest.raises(HTTPException) as exc:
        session_title.opening_text(messages, 3)
    assert exc.value.status_code == 409
    assert "第三个问题" not in session_title.opening_text(
        [message("首问", 2), message("次问", 2), message("第三个问题", 2)],
        2,
    )


@pytest.mark.anyio
async def test_title_route_uses_only_first_two_turns_preserves_order_and_caches(
    db_session,
    monkeypatch,
):
    owner = User(
        name="测试",
        username=str(uuid4()),
        role="user",
        status="active",
        auth_source="local",
    )
    db_session.add(owner)
    await db_session.flush()
    repo = AgentRepository()
    session = await repo.create_session(
        db_session,
        user_id=owner.id,
        context={"channel": "web"},
        title="原标题",
    )
    original_time = session.updated_at
    for role, text in [
        ("user", "请检查供应商，联系人：示例姓名 " + "甲" * 200 + "尾部"),
        ("tool", "内部调用"),
        ("assistant", "已核对资质"),
        ("user", "补充到期日"),
        ("assistant", "涉及三条记录"),
        ("user", "另一个话题"),
    ]:
        await repo.add_message(
            db_session,
            session_id=session.id,
            role=role,
            content=text,
            user_id=owner.id,
            metadata={
                "grant_version": owner.grant_version,
                "attachments": ["附件内容"],
            },
        )
    app = FastAPI()
    app.include_router(api.router, prefix="/agent")
    app.dependency_overrides[get_db] = lambda: db_session
    actor = User(id=uuid4())
    app.dependency_overrides[require_current_user] = lambda: actor
    chat = AsyncMock(
        side_effect=[LLMConfigError("missing config"), "「供应商资质到期核对」"]
    )
    monkeypatch.setattr(session_title, "llm_client", SimpleNamespace(chat=chat))
    path = f"/agent/sessions/{session.id}/summarize-title"
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (
            await client.post("/agent/sessions/bad/summarize-title")
        ).status_code == 422
        assert (await client.post(path)).status_code == 404
        chat.assert_not_awaited()
        actor = owner
        failed = await client.post(path)
        assert failed.status_code == 503 and "missing config" not in failed.text
        assert session.title == "原标题"
        response = await client.post(path)
        assert response.status_code == 200
        assert response.json()["data"] == {"title": "供应商资质到期核对"}
        assert (await client.post(path)).json()["data"] == response.json()["data"]
        assert chat.await_count == 2
        history = (await client.get("/agent/sessions")).json()["data"]["items"][0]
        assert history["title_generated"] and history["title"] == "供应商资质到期核对"
        await db_session.refresh(session)
        assert (
            session.updated_at == original_time and session.context["channel"] == "web"
        )
    args = chat.await_args.kwargs
    sample = args["messages"][1]["content"]
    assert "供应商" in sample and "补充到期日" in sample and "涉及三条记录" in sample
    assert all(
        text not in sample
        for text in ("内部调用", "附件内容", "另一个话题", "尾部", "示例姓名")
    )
    assert args["max_tokens"] == 48 and args["response_format"] is None
