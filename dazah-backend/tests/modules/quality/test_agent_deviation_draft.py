from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.modules.quality import agent_tools


async def test_deviation_draft_uses_business_service_without_closing_or_committing(
    monkeypatch,
):
    create = AsyncMock(return_value={"id": "draft"})
    monkeypatch.setattr(agent_tools.quality_deviation, "create_deviation", create)
    user = SimpleNamespace(id=uuid4())
    fields = {
        "title": "模拟偏差",
        "description": "待人工调查",
        "department": "模拟部门",
        "affected_items": "模拟品",
    }
    with pytest.raises(ValidationError):
        agent_tools.DeviationDraftInput.model_validate({**fields, "is_closed": True})
    result = await agent_tools.create_deviation_draft(
        SimpleNamespace(db=object(), user=user, user_id=user.id),
        agent_tools.DeviationDraftInput.model_validate(fields),
    )
    assert result["id"] == "draft"
    assert create.await_args.args[1].is_closed is False
    assert create.await_args.kwargs["commit"] is False
