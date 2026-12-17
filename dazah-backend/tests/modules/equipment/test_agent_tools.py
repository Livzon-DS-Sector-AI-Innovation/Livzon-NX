from datetime import UTC, date, datetime
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.agent import api
from app.modules.agent.access_scope import AgentAccessScopeService
from app.modules.equipment import agent_tools
from app.modules.equipment.models.equipment import Equipment, Location
from app.modules.equipment.models.repair_ledger import RepairRecord
from app.platform.identity import deps
from app.platform.identity.models import User, UserPageGrant
from app.platform.identity.rbac import seed_menus


@pytest.mark.asyncio
async def test_equipment_agent_uses_the_authorized_workshop_and_returns_minimal_rows(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await seed_menus(db_session)
    marker = uuid4().hex
    actor = User(name="设备查询测试员", role="user", tenant_key="local")
    location = Location(name=marker, code=marker)
    db_session.add_all([actor, location])
    await db_session.flush()
    db_session.add_all(
        [
            UserPageGrant(
                user_id=actor.id,
                page_key=f"equipment:{page}",
                permissions=["access", "query"],
                visible_sections=["201-1"],
                scope_type="not_applicable",
            )
            for page in ("assets", "inspection", "maintenance")
        ]
    )
    for workshop in ("201-1", "201-2"):
        db_session.add_all(
            [
                Equipment(
                    name=marker,
                    equipment_no=f"{marker}-{workshop}",
                    workshop_code=workshop,
                    location_id=location.id,
                ),
                RepairRecord(
                    workshop_code=workshop,
                    record_id=marker,
                    equipment_text=marker,
                    result="待复核",
                    person_text="应隐藏人员姓名",
                ),
            ]
        )
    await db_session.flush()
    await AgentAccessScopeService().synchronize(
        db_session,
        user_id=actor.id,
        actor_id=actor.id,
    )
    sync_states = AsyncMock(
        return_value=[
            {
                "table_key": "today",
                "last_synced_at": datetime(2026, 12, 9, 2, tzinfo=UTC),
                "last_status": "success",
                "last_message": "内部状态详情",
            }
        ]
    )
    summary = AsyncMock(
        return_value={
            "date": date(2026, 12, 9),
            "total_devices": 5,
            "inspected": 2,
            "abnormal": 1,
            "am_inspected": 2,
            "pm_inspected": 1,
        }
    )
    monkeypatch.setattr(
        agent_tools.inspection_feishu_mirror, "get_sync_states", sync_states
    )
    monkeypatch.setattr(agent_tools.inspection_feishu_mirror, "today_summary", summary)

    app = FastAPI()
    app.include_router(api.router, prefix="/agent")
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[deps.get_current_user] = lambda: actor
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        for operation in ("equipment.list_assets", "equipment.list_repair_records"):
            response = await client.post(
                "/agent/control/tools/execute",
                json={
                    "operation": operation,
                    "params": {"workshop": "201-1", "keyword": marker},
                },
            )
            assert response.status_code == 200, response.text
            result = response.json()["data"]
            assert result["ok"] and not result["requires_confirmation"]
            assert result["data"]["total"] == 1
            (row,) = result["data"]["items"]
            assert row["workshop_code"] == "201-1"
            assert "person_text" not in row and "raw_fields" not in row
            blocked = await client.post(
                "/agent/control/tools/execute",
                json={
                    "operation": operation,
                    "params": {"workshop": "201-2", "keyword": marker},
                },
            )
            assert blocked.status_code == 403

        db_session.add(RepairRecord(
            workshop_code="201-1", record_id=uuid4().hex, equipment_text=marker,
        ))
        await db_session.flush()
        for code, expected in (("201-1", 200), ("201-2", 403)):
            ranked = await client.post(
                "/agent/control/tools/execute",
                json={
                    "operation": "equipment.get_repeat_repairs",
                    "params": {"workshop": code, "limit": 50},
                },
            )
            assert ranked.status_code == expected
            if expected == 200:
                rows = ranked.json()["data"]["data"]["rows"]
                assert any(
                    r["equipment_text"] == marker and r["times"] == 2 for r in rows
                )
                assert all(r["times"] > 1 for r in rows)

        def progress(workshop: str):
            return {
                "operation": "equipment.get_inspection_progress",
                "params": {"workshop": workshop},
            }

        denied = await client.post(
            "/agent/control/tools/execute", json=progress("201-2")
        )
        assert denied.status_code == 403
        sync_states.assert_not_awaited()
        ok = await client.post("/agent/control/tools/execute", json=progress("201-1"))
        assert ok.status_code == 200
        data = ok.json()["data"]["data"]
        assert data["inspected"] == 2 and data["last_synced_at"]
        assert "last_message" not in data
        summary.assert_awaited_once_with(db_session, "201-1")
        sync_states.return_value = []
        missing = await client.post(
            "/agent/control/tools/execute", json=progress("201-1")
        )
        assert missing.status_code == 404
