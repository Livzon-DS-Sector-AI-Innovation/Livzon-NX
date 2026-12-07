"""检修汇总全厂默认设置：读取、保存、恢复与权限。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.router import api_router
from app.core.database import get_db
from app.core.exceptions import AppException
from app.modules.equipment.models.repair_ledger import RepairSummarySettings
from app.modules.equipment.service import repair_ledger as service
from app.modules.equipment.service import workshop as workshop_service
from app.platform.identity.deps import get_current_user
from app.platform.identity.models import User
from app.platform.identity.page_permissions import PagePermissionService


@pytest.fixture
async def summary_client(
    _equipment_session: AsyncSession, test_reporter: User
) -> AsyncIterator[AsyncClient]:
    # Run the mounted routes and permission dependencies without Redis admission.
    app = FastAPI()
    app.include_router(api_router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: _equipment_session
    app.dependency_overrides[get_current_user] = lambda: test_reporter
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client


async def _purge(db: AsyncSession) -> None:
    # 不能 rollback：client 共用会话里的测试用户尚未提交，回滚会触发 updated_by 外键失败
    await db.execute(delete(RepairSummarySettings))
    await db.commit()


async def test_settings_defaults_update_and_reset(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        workshop_service,
        "list_enabled",
        AsyncMock(
            return_value=[SimpleNamespace(code="102-1", name="102一车间")]
        ),
    )
    await _purge(db_session)
    try:
        defaults = await service.get_summary_settings(db_session)
        assert defaults == {
            "sort_field": "workshop",
            "sort_order": "ascend",
            "range_key": "30d",
            "workshops": None,
            "updated_by_name": None,
            "updated_at": None,
        }

        updated = await service.update_summary_settings(
            db_session,
            sort_field="repair_count",
            sort_order="descend",
            range_key="90d",
            workshops=["102-1", "not-exist"],
            updated_by=None,
        )
        # 不存在的车间被过滤掉
        assert updated["workshops"] == ["102-1"]
        assert updated["sort_field"] == "repair_count"
        assert updated["sort_order"] == "descend"
        assert updated["range_key"] == "90d"

        read_back = await service.get_summary_settings(db_session)
        assert read_back["sort_field"] == "repair_count"
        assert read_back["workshops"] == ["102-1"]

        reset = await service.reset_summary_settings(
            db_session, updated_by=None
        )
        assert reset["sort_field"] == "workshop"
        assert reset["sort_order"] == "ascend"
        assert reset["range_key"] == "30d"
        assert reset["workshops"] is None
    finally:
        await _purge(db_session)


async def test_settings_reject_invalid_values(db_session: AsyncSession) -> None:
    with pytest.raises(AppException, match="排序字段"):
        await service.update_summary_settings(
            db_session,
            sort_field="bad",
            sort_order="ascend",
            range_key="30d",
            workshops=None,
            updated_by=None,
        )


@pytest.mark.parametrize(
    ("page_key", "permissions", "expected"),
    [
        ("equipment:maintenance", ["access", "query", "operate"], False),
        ("equipment:summary", ["access", "query"], False),
        ("equipment:summary", ["access", "query", "operate"], True),
    ],
)
async def test_settings_require_summary_operate_grant(
    monkeypatch: pytest.MonkeyPatch, page_key, permissions, expected
) -> None:
    get_grants = AsyncMock(return_value=[
        SimpleNamespace(page_key=page_key, permissions=permissions)
    ])
    monkeypatch.setattr(PagePermissionService, "effective_grants", get_grants)
    db = AsyncMock(spec=AsyncSession)
    user = User(name="检修汇总用户", role="user")

    assert await service.can_edit_summary_settings(db, user) is expected
    get_grants.assert_awaited_once_with(db, user=user)


async def test_settings_endpoints_read_save_and_reset(
    _equipment_session: AsyncSession, summary_client: AsyncClient
) -> None:
    await _purge(_equipment_session)
    try:
        response = await summary_client.get(
            "/api/v1/equipment/repair/summary/settings"
        )
        assert response.status_code == 200
        payload = response.json()["data"]
        assert payload["sort_field"] == "workshop"
        assert payload["range_key"] == "30d"
        assert payload["can_edit"] is True

        saved = await summary_client.put(
            "/api/v1/equipment/repair/summary/settings",
            json={
                "sort_field": "abnormal_count",
                "sort_order": "descend",
                "range_key": "year",
                "workshops": [],
            },
        )
        assert saved.status_code == 200
        assert saved.json()["data"]["sort_field"] == "abnormal_count"
        assert saved.json()["data"]["range_key"] == "year"
        assert saved.json()["data"]["workshops"] is None

        reset = await summary_client.delete(
            "/api/v1/equipment/repair/summary/settings"
        )
        assert reset.status_code == 200
        assert reset.json()["data"]["sort_field"] == "workshop"
        assert reset.json()["data"]["range_key"] == "30d"
    finally:
        await _purge(_equipment_session)


async def test_settings_write_requires_operate_permission(
    summary_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        service,
        "can_edit_summary_settings",
        AsyncMock(return_value=False),
    )
    response = await summary_client.put(
        "/api/v1/equipment/repair/summary/settings",
        json={
            "sort_field": "workshop",
            "sort_order": "ascend",
            "range_key": "30d",
            "workshops": None,
        },
    )
    assert response.status_code == 403
