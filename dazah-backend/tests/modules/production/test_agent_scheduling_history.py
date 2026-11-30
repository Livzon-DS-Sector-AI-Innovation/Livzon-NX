from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from app.modules.production import agent_tools


async def test_read_scheduling_history_exposes_only_archive_metadata(monkeypatch):
    row = SimpleNamespace(
        id=uuid4(),
        updated_at=datetime.now(UTC),
        params={"private": "not returned"},
    )
    read = AsyncMock(return_value=([(row, "operator")], 1))
    monkeypatch.setattr(agent_tools, "list_draft_records", read)
    db = object()
    result = await agent_tools.list_scheduling_drafts(
        SimpleNamespace(db=db),
        agent_tools.PageInput(page_size=5),
    )
    read.assert_awaited_once_with(
        db, product_code=agent_tools.DRAFT_PRODUCT, page=1, page_size=5,
    )
    assert result["data"] == [
        {"id": str(row.id), "updated_at": row.updated_at.isoformat()}
    ]
