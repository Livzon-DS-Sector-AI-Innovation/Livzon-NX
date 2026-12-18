"""Equipment tool inputs must resolve the old MC code before authorization."""

from unittest.mock import AsyncMock, Mock

import pytest
from pydantic import ValidationError

from app.core.exceptions import ForbiddenException
from app.modules.agent.tools import ToolContext
from app.modules.equipment import agent_tools as tools
from app.modules.equipment.service import equipment
from app.platform.identity.data_scope import current_page_visible_sections


@pytest.mark.parametrize(
    "model",
    [
        tools.EquipmentLedgerQuery,
        tools.WorkshopInput,
        tools.RepairQuery,
        tools.FrequencyQuery,
    ],
)
def test_old_mc_tool_input_preserves_other_workshops(
    model: type[tools.EquipmentQuery | tools.WorkshopInput],
) -> None:
    for code in ("201-2", "201-2-mc", "201-2-dr", "201-3"):
        query = model.model_validate({"workshop": code})
        assert query.workshop == ("201-2-mc" if code == "201-2" else code)
    with pytest.raises(ValidationError):
        model.model_validate({"workshop": "201-2*"})


async def test_old_mc_tool_input_requires_mc_grant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context = Mock(spec=ToolContext)
    context.db = AsyncMock()
    lookup = AsyncMock(return_value=([], 0))
    monkeypatch.setattr(equipment, "get_equipments", lookup)
    query = tools.EquipmentLedgerQuery(workshop="201-2")
    scope = current_page_visible_sections.set(["201-2-dr"])
    try:
        with pytest.raises(ForbiddenException):
            await tools.list_assets(context, query)
        lookup.assert_not_awaited()
    finally:
        current_page_visible_sections.reset(scope)

    scope = current_page_visible_sections.set(["201-2-mc"])
    try:
        await tools.list_assets(context, query)
        lookup.assert_awaited_once()
        assert lookup.await_args is not None
        assert lookup.await_args.kwargs["workshop_code"] == "201-2-mc"
    finally:
        current_page_visible_sections.reset(scope)
