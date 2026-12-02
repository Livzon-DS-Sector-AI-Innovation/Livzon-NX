"""Verify registered CAPA tools use the granted department scope."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.modules.agent.schemas import (
    AgentToolExecuteRequest,
    AgentToolExecuteResponse,
    AgentTrustedSubject,
)
from app.modules.agent.tool_registration import ensure_agent_tools_registered
from app.modules.agent.tools import ToolExecutor
from app.modules.quality.models import CAPA, Deviation
from app.platform.identity.models import Department, User
from app.platform.identity.schemas import PageDataScopeInput


@pytest.fixture
async def capa_tool_call(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> SimpleNamespace:
    suffix = uuid4().hex
    allowed = Department(feishu_department_id=f"demo-{suffix}", name=f"允许-{suffix}")
    other = Department(feishu_department_id=f"outside-{suffix}", name=f"其他-{suffix}")
    own = CAPA(
        capa_code=f"CAPA-own-{suffix}", title="示例纠正", department=allowed.name
    )
    outside = CAPA(
        capa_code=f"CAPA-other-{suffix}", title="示例纠正", department=other.name
    )
    deviation = Deviation(
        deviation_code=f"DEV-other-{suffix}", title="示例偏差", department=other.name
    )
    db_session.add_all([allowed, other, own, outside, deviation])
    await db_session.flush()
    ensure_agent_tools_registered()
    executor = ToolExecutor()
    actor = User(id=uuid4(), role="user", department=allowed.name)

    async def invoke(
        operation: str, params: dict[str, str] | None = None
    ) -> AgentToolExecuteResponse:
        spec = executor.registry.require(operation)
        grant = SimpleNamespace(
            page_key=spec.page_keys[0],
            data_scope=PageDataScopeInput(
                scope_type="departments", department_ids=[allowed.feishu_department_id]
            ),
            visible_sections=(),
        )
        monkeypatch.setattr(
            executor, "_resolve_tool_page_grant", AsyncMock(return_value=grant)
        )
        request = AgentToolExecuteRequest(
            operation=operation,
            params=params or {},
            subject=AgentTrustedSubject(
                tenant_id="demo", user_id=actor.id, source="web"
            ),
        )
        return await executor._invoke_tool(
            db_session,
            spec=spec,
            request=request,
            validated=spec.input_model.model_validate(request.params),
            session_id=None,
            user_id=actor.id,
            user=actor,
            agent_service=None,
        )

    return SimpleNamespace(invoke=invoke, own=own, outside=outside, deviation=deviation)


async def test_capa_tool_lists_and_counts_only_authorized_records(
    capa_tool_call: SimpleNamespace,
) -> None:
    fixture = capa_tool_call
    result = await fixture.invoke("quality.list_capas")
    assert result.data["total"] == 1
    assert [str(item["id"]) for item in result.data["items"]] == [str(fixture.own.id)]
    statistics = await fixture.invoke("quality.get_capa_statistics")
    assert statistics.data["total"] == 1


async def test_capa_tool_checks_record_and_deviation_ownership(
    capa_tool_call: SimpleNamespace,
) -> None:
    fixture = capa_tool_call
    owned = await fixture.invoke("quality.get_capa", {"capa_id": str(fixture.own.id)})
    assert str(owned.data["id"]) == str(fixture.own.id)
    with pytest.raises(HTTPException) as read:
        await fixture.invoke("quality.get_capa", {"capa_id": str(fixture.outside.id)})
    assert read.value.status_code == 403

    with pytest.raises(HTTPException) as link:
        await fixture.invoke(
            "quality.link_capa_deviation",
            {"capa_id": str(fixture.own.id), "deviation_id": str(fixture.deviation.id)},
        )
    assert link.value.status_code == 403
    assert fixture.own.deviation_id is None


async def test_capa_tool_rejects_duplicate_number_before_updating(
    capa_tool_call: SimpleNamespace,
) -> None:
    fixture = capa_tool_call
    original = fixture.own.capa_code
    with pytest.raises(AppException, match="CAPA编号已存在"):
        await fixture.invoke(
            "quality.update_capa",
            {"capa_id": str(fixture.own.id), "capa_code": fixture.outside.capa_code},
        )
    assert fixture.own.capa_code == original
