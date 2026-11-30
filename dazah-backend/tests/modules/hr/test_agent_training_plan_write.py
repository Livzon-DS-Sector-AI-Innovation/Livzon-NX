from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.modules.hr import agent_tools


async def test_training_plan_write_rejects_other_departments(monkeypatch):
    scope = SimpleNamespace(
        is_all=False,
        department_names={"模拟部门甲"},
        allows=lambda value: value == "模拟部门甲",
    )
    monkeypatch.setattr(
        agent_tools,
        "resolve_user_department_scope",
        AsyncMock(return_value=scope),
    )
    create = AsyncMock(
        return_value=SimpleNamespace(id=uuid4(), department="模拟部门甲")
    )
    monkeypatch.setattr(agent_tools.AnnualTrainingPlanService, "create_plan", create)
    monkeypatch.setattr(
        agent_tools.AnnualTrainingPlanService, "__init__", lambda *_: None
    )
    context = SimpleNamespace(db=object(), user=object())
    with pytest.raises(HTTPException) as denied:
        await agent_tools.create_department_training_plan(
            context,
            agent_tools.DepartmentTrainingPlanInput(year=2026, department="模拟部门乙"),
        )
    assert denied.value.status_code == 403
    create.assert_not_awaited()
    data = agent_tools.DepartmentTrainingPlanInput(year=2026, department="模拟部门甲")
    assert "id" in await agent_tools.create_department_training_plan(context, data)
    assert create.await_args.args[0].plan_level == "部门级"
