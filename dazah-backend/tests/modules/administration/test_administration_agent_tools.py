from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.administration.agent_tools import DORMITORY_PAGE, NOTICE_PAGE
from app.modules.administration.models import AdministrationNotice
from app.modules.administration.schemas import (
    DormitoryOccupancyStats,
    DormitoryRoomSummary,
)
from app.modules.administration.service import AdministrationDormitoryService
from app.modules.agent import api
from app.modules.agent.access_scope import AgentAccessScopeService
from app.platform.identity import deps
from app.platform.identity.models import Menu, User, UserPageGrant
from app.platform.identity.rbac import seed_menus


@pytest.mark.asyncio
async def test_administration_agent_filters_notice_metadata_and_checks_each_page(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await seed_menus(db_session)
    notice_menu = await db_session.scalar(select(Menu).where(Menu.key == NOTICE_PAGE))
    assert notice_menu is not None
    notice_menu.status = "disabled"
    marker = uuid4().hex
    actor = User(name="行政查询测试员", role="user", tenant_key="local")
    db_session.add(actor)
    await db_session.flush()
    notice_grant = UserPageGrant(
        user_id=actor.id,
        page_key=NOTICE_PAGE,
        permissions=["access", "query"],
        scope_type="all",
    )

    def notice(category: str, *, deleted: bool = False) -> AdministrationNotice:
        return AdministrationNotice(
            notice_no=marker,
            title=f"模拟通知 {marker}",
            category=category,
            search_text=marker,
            publisher="办公室",
            content="公告正文",
            remark="内部备注",
            source_file_name="原文.docx",
            is_deleted=deleted,
        )

    published = notice("演练通知")
    deleted = notice("演练通知", deleted=True)
    db_session.add_all([notice_grant, published, deleted, notice("其他通知")])
    await db_session.flush()
    scopes = AgentAccessScopeService()
    await scopes.synchronize(db_session, user_id=actor.id, actor_id=actor.id)

    synced = datetime(2026, 7, 1, tzinfo=UTC)
    dormitory_stats = AsyncMock(
        return_value=DormitoryOccupancyStats(
            total_rooms=1,
            total_beds=2,
            empty_rooms=1,
            synced_at=synced,
            empty_room_list=[DormitoryRoomSummary(room_no="模拟房号")],
        )
    )
    monkeypatch.setattr(
        AdministrationDormitoryService, "get_dashboard_stats", dormitory_stats
    )

    app = FastAPI()
    app.include_router(api.router, prefix="/agent")
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[deps.get_current_user] = lambda: actor
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        url = "/agent/control/tools/execute"
        query = {
            "operation": "administration.list_notices",
            "params": {"keyword": marker, "notice_category": "演练通知"},
        }
        assert (await client.post(url, json=query)).status_code == 403
        notice_menu.status = "active"
        await db_session.flush()
        await scopes.synchronize(db_session, user_id=actor.id, actor_id=actor.id)
        response = await client.post(url, json=query)
        assert response.status_code == 200, response.text
        result = response.json()["data"]
        assert result["ok"] and not result["requires_confirmation"]
        assert result["meta"]["page_key"] == NOTICE_PAGE
        assert result["data"]["total"] == 1
        (row,) = result["data"]["items"]
        assert row == {
            "id": str(published.id),
            "notice_no": marker,
            "title": published.title,
            "publisher": "办公室",
            "category": "演练通知",
            "published_at": None,
        }
        for record, status_code in [(published, 200), (deleted, 404)]:
            detail = await client.post(
                url,
                json={
                    "operation": "administration.get_notice",
                    "params": {"notice_id": str(record.id)},
                },
            )
            assert detail.status_code == status_code
            if status_code == 200:
                assert detail.json()["data"]["data"] == row

        dormitory_query = {"operation": "administration.get_dormitory_stats"}
        denied = await client.post(url, json=dormitory_query)
        assert denied.status_code == 403
        dormitory_stats.assert_not_awaited()

        db_session.add(
            UserPageGrant(
                user_id=actor.id,
                page_key=DORMITORY_PAGE,
                permissions=["access", "query"],
                scope_type="all",
            )
        )
        await db_session.flush()
        await scopes.synchronize(db_session, user_id=actor.id, actor_id=actor.id)
        response = await client.post(url, json=dormitory_query)
        assert response.status_code == 200
        result = response.json()["data"]
        assert result["meta"]["page_key"] == DORMITORY_PAGE
        assert result["data"] == {
            "total_rooms": 1,
            "total_beds": 2,
            "empty_rooms": 1,
            "full_rooms": 0,
            "partial_rooms": 0,
            "occupied_beds": 0,
            "occupancy_rate": 0.0,
            "synced_at": "2026-07-01T00:00:00Z",
        }
        dormitory_stats.assert_awaited_once()
