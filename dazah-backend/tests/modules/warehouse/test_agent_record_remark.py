from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.modules.warehouse import agent_tools


async def test_warehouse_remark_is_bound_to_selected_page_and_record(monkeypatch):
    write = AsyncMock(return_value={"record_id": "rec-demo"})
    monkeypatch.setattr(
        agent_tools.WarehouseService,
        "update_material_page_record",
        write,
    )
    binding = {"page_key": "warehouse:materials:raw-detail"}
    context = SimpleNamespace(
        db=None, raw_request=SimpleNamespace(execution_context=binding)
    )
    data = agent_tools.WarehouseRemarkInput(
        page_key="raw-ledger",
        record_id="rec-demo",
        remark="验证备注",
    )
    with pytest.raises(HTTPException) as denied:
        await agent_tools.update_page_record_remark(context, data)
    assert denied.value.status_code == 403
    write.assert_not_awaited()
    binding["page_key"] = "warehouse:materials:raw-ledger"
    assert await agent_tools.update_page_record_remark(context, data) == {
        "id": "rec-demo"
    }
    write.assert_awaited_once_with("raw-ledger", "rec-demo", {"备注": "验证备注"})
