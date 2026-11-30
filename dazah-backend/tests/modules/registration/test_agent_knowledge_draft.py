from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.modules.registration import agent_tools


async def test_registration_article_tool_can_only_save_a_draft(monkeypatch):
    article_id = uuid4()
    create = AsyncMock(return_value=SimpleNamespace(id=article_id))
    monkeypatch.setattr(
        agent_tools.RegistrationKnowledgeService, "create_article", create
    )
    fields = {"category_id": uuid4(), "title": "模拟文章", "content": "模拟正文"}
    with pytest.raises(ValidationError):
        agent_tools.KnowledgeDraftInput.model_validate({**fields, "is_published": True})
    result = await agent_tools.create_knowledge_draft(
        SimpleNamespace(db=object()),
        agent_tools.KnowledgeDraftInput.model_validate(fields),
    )
    assert result == {"id": str(article_id)}
    assert create.await_args.args[0].is_published is False
    assert create.await_args.kwargs == {"commit": False}
