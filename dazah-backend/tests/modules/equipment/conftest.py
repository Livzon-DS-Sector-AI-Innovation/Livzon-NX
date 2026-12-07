"""Equipment module test fixtures."""

import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.core.database import get_db
from app.main import app
from app.platform.identity.deps import get_current_user
from app.platform.identity.models import User
from tests.db_safety import get_pytest_database_url

settings = get_settings()

_test_engine = create_async_engine(
    get_pytest_database_url(settings),
    poolclass=pool.NullPool,
)
_test_session_factory = async_sessionmaker(
    _test_engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def isolated_equipment_uploads(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """把设备台账 API 的上传目录隔离到临时目录，避免测试写真实 uploads。"""
    from app.modules.equipment.api import equipment as equipment_api

    upload_root = tmp_path / "uploads"
    fake_settings = SimpleNamespace(UPLOAD_DIR=str(upload_root))
    monkeypatch.setattr(equipment_api, "get_settings", lambda: fake_settings)
    return upload_root


@pytest.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    """Provide an AsyncSession that rolls back after each test."""
    async with _test_session_factory() as session:
        yield session
        await session.rollback()


@pytest.fixture
async def _equipment_session() -> AsyncIterator[AsyncSession]:
    """Shared session for equipment API tests with test users pre-created."""
    async with _test_session_factory() as session:
        yield session
        await session.rollback()


@pytest.fixture
async def test_reporter(_equipment_session: AsyncSession) -> User:
    """Create a test reporter user in the shared session."""
    user = User(
        name="测试报修人",
        employee_no=f"EMP-R-{uuid.uuid4().hex[:8]}",
        role="admin",
        status="active",
    )
    _equipment_session.add(user)
    await _equipment_session.flush()
    await _equipment_session.refresh(user)
    return user


@pytest.fixture
async def test_assignee(_equipment_session: AsyncSession) -> User:
    """Create a test assignee user in the shared session."""
    user = User(name="测试维修员", employee_no=f"EMP-A-{uuid.uuid4().hex[:8]}")
    _equipment_session.add(user)
    await _equipment_session.flush()
    await _equipment_session.refresh(user)
    return user


@pytest.fixture
async def client(
    _equipment_session: AsyncSession,
    test_reporter: User,
) -> AsyncIterator[AsyncClient]:
    """Provide an AsyncClient with get_db and get_current_user overridden."""
    session = _equipment_session

    async def _override_get_db() -> AsyncIterator[AsyncSession]:
        try:
            yield session
        finally:
            pass

    async def _override_get_current_user() -> User:
        return test_reporter

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_current_user] = _override_get_current_user
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.clear()


@pytest.fixture
async def legacy_client(
    _equipment_session: AsyncSession,
    test_reporter: User,
) -> AsyncIterator[AsyncClient]:
    """Exercise retained business handlers in an isolated test application."""
    from app.modules.equipment.api import (
        calibration,
        cost,
        equipment,
        failure_codes,
        health,
        inspection_feishu,
        knowledge,
        purchase_suggestion,
        work_orders,
        workshops,
    )

    test_app = FastAPI(exception_handlers=app.exception_handlers)
    for prefix, subrouter in (
        ("", equipment.router),
        ("/maintenance/failure-codes", failure_codes.router),
        ("/maintenance", cost.router),
        ("/maintenance/work-orders", work_orders.router),
        ("/maintenance/calibration", calibration.router),
        ("/spare-parts/purchase-suggestions", purchase_suggestion.router),
        ("/inspection", inspection_feishu.router),
        ("/health", health.router),
        ("/repair-knowledge", knowledge.router),
        ("/workshops", workshops.router),
    ):
        test_app.include_router(subrouter, prefix=f"/api/v1/equipment{prefix}")
    test_app.dependency_overrides[get_db] = lambda: _equipment_session
    test_app.dependency_overrides[get_current_user] = lambda: test_reporter
    async with AsyncClient(
        transport=ASGITransport(app=test_app), base_url="http://test"
    ) as ac:
        yield ac


@pytest.fixture(autouse=True)
def _disable_repair_ledger(monkeypatch):
    """测试中禁用飞书台账同步（后台任务会逃逸测试事件循环）。"""
    from app.modules.equipment.feishu import repair_ledger

    monkeypatch.setattr(repair_ledger, "ledger_enabled", lambda: False)


@pytest.fixture(autouse=True)
async def _purge_dependent_rows(db_session: AsyncSession):
    """每个测试前清空方案B/C/E 引入的从属表（事件/建议/流水/费率）。

    这些表外键引用工单/备件，残留会阻塞既有测试的清理逻辑
    （如 spare_part_sync、work_order 删除夹具）。
    """
    from sqlalchemy import delete

    from app.modules.equipment.models import (
        MaintenanceLaborRate,
        SparePartPurchaseSuggestion,
        SparePartTransaction,
        WorkOrderEvent,
    )

    await db_session.execute(delete(WorkOrderEvent))
    await db_session.execute(delete(SparePartPurchaseSuggestion))
    await db_session.execute(delete(SparePartTransaction))
    await db_session.execute(delete(MaintenanceLaborRate))
    await db_session.commit()
    yield


@pytest.fixture(autouse=True)
def _disable_health_background_tasks(monkeypatch):
    """禁用健康档案/知识案例的后台任务（ensure_future 会以应用库
    会话逃逸测试事件循环，与 _disable_repair_ledger 同理）。"""
    from app.modules.equipment.service import health as health_service
    from app.modules.equipment.service import knowledge as knowledge_service

    monkeypatch.setattr(
        health_service, "schedule_profile_refresh", lambda *_a, **_k: None
    )
    monkeypatch.setattr(
        health_service, "_schedule_jump_notification", lambda *_a, **_k: None
    )
    monkeypatch.setattr(
        knowledge_service, "schedule_draft_processing", lambda *_a, **_k: None
    )
