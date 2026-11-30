from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.modules.procurement import agent_tools
from app.platform.identity.data_scope import current_page_actor, current_page_key


def test_purchase_request_query_category_uses_business_codes():
    with pytest.raises(ValidationError):
        agent_tools.PurchaseRequestListInput.model_validate(
            {"category": "request-office"},
        )
    data = agent_tools.PurchaseRequestListInput.model_validate({"category": "office"})
    assert data.model_dump(mode="json")["category"] == "office"
    assert agent_tools.PurchaseRequestListInput().category is None


async def test_approval_queue_checks_the_actual_page_role(monkeypatch):
    query = AsyncMock(return_value=([], 0))
    monkeypatch.setattr(agent_tools, "list_purchase_requests", query)
    page = current_page_key.set(
        "purchasing:approval:approval-office:approval-office-department-head"
    )
    actor = current_page_actor.set(SimpleNamespace(name="模拟审批人", role="employee"))
    try:
        context = SimpleNamespace(db=object())
        data = agent_tools.ApprovalQueueInput(
            category="office", approval_role="department_head"
        )
        other_role = agent_tools.PurchaseApprovalRole.general_manager
        with pytest.raises(HTTPException) as denied:
            await agent_tools.list_approval_queue(
                context,
                data.model_copy(
                    update={
                        "approval_role": other_role
                    }
                ),
            )
        assert denied.value.status_code == 403
        query.assert_not_awaited()
        result = await agent_tools.list_approval_queue(context, data)
        assert result["meta"]["total"] == 0
        assert query.await_args.kwargs["approval_role"] == "department_head"
    finally:
        current_page_actor.reset(actor)
        current_page_key.reset(page)
