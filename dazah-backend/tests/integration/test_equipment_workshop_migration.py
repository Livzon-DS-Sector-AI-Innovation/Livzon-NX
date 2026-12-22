"""Verify equipment deployment defaults on an isolated PostgreSQL registry."""

from collections.abc import Sequence
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.modules.equipment.api import workshops
from app.modules.equipment.models.workshop import EquipmentWorkshop
from app.modules.equipment.public_api import workshop_scope_options
from app.modules.equipment.service import workshop
from app.platform.identity.models import User


@pytest.fixture
async def registry(db_session: AsyncSession) -> AsyncSession:
    connection = await db_session.connection(
        execution_options={"schema_translate_map": {"equipment": "pg_temp"}}
    )
    await connection.execute(
        sa.text(
            "CREATE TEMP TABLE workshops "
            "(LIKE equipment.workshops INCLUDING ALL) ON COMMIT DROP"
        )
    )
    return db_session


async def _apply(session: AsyncSession, *steps: str) -> None:
    script = ScriptDirectory.from_config(Config("alembic.ini"))
    revision = script.get_revision("eac851f71d42")
    assert revision is not None

    def run(connection: Connection) -> None:
        with Operations.context(MigrationContext.configure(connection)):
            for step in steps:
                getattr(revision.module, step)()

    await (await session.connection()).run_sync(run)
    session.expire_all()


async def _seed_original(session: AsyncSession) -> None:
    script = ScriptDirectory.from_config(Config("alembic.ini"))
    original = script.get_revision("a3d8c1f6e2b7")
    assert original is not None
    session.add_all(
        EquipmentWorkshop(code=code, name=name)
        for code, name in original.module._SEED_WORKSHOPS
    )
    await session.flush()


async def _snapshot(session: AsyncSession) -> Sequence[sa.Row[tuple[object, ...]]]:
    result = await session.execute(
        sa.select(EquipmentWorkshop.__table__).order_by(EquipmentWorkshop.code)
    )
    return result.all()


async def test_original_registry_exposes_twelve_workshops(
    registry: AsyncSession,
) -> None:
    await _seed_original(registry)
    original = await registry.scalar(
        sa.select(EquipmentWorkshop).where(EquipmentWorkshop.code == "201-2")
    )
    assert original is not None
    original.feishu_chat_id = "test-routing"
    await registry.flush()
    original_id = original.id
    assert len(await workshop.list_enabled(registry)) == 9

    await _apply(registry, "upgrade")

    app = FastAPI()
    app.include_router(workshops.router, prefix="/api/v1/equipment/workshops")
    app.dependency_overrides[get_db] = lambda: registry
    app.dependency_overrides[get_current_user] = lambda: User(id=uuid4())
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as c:
        response = await c.get("/api/v1/equipment/workshops")
    assert response.status_code == 200
    rows = response.json()["data"]
    assert len(rows) == 12
    labels = {row["code"]: row["name"] for row in rows}
    assert labels == await workshop_scope_options(registry)
    assert labels["201-2"] == "201二车间（MC）"
    assert labels["201-2-dr"] == "201二车间（DR）"
    assert labels["power"] == "动力部"
    assert labels["wastewater"] == "污水车间"
    existing = await registry.get(EquipmentWorkshop, original_id)
    assert existing is not None and existing.code == "201-2"
    assert existing.feishu_chat_id == "test-routing"
    assert all(
        not row.feishu_chat_id
        for row in await workshop.list_all(registry)
        if row.code != "201-2"
    )

    before = await _snapshot(registry)
    await _apply(registry, "upgrade", "downgrade", "upgrade")
    assert await _snapshot(registry) == before


async def test_preserve_site_names_and_inactive_rows(registry: AsyncSession) -> None:
    registry.add_all(
        [
            EquipmentWorkshop(code="201-2", name="二车间自定义"),
            EquipmentWorkshop(code="201-2-dr", name="DR车间", is_enabled=False),
            EquipmentWorkshop(code="power", name="公用工程", is_deleted=True),
            EquipmentWorkshop(code="other", name="其他车间"),
        ]
    )
    await registry.flush()
    await _apply(registry, "upgrade")
    assert await workshop_scope_options(registry) == {
        "201-2": "二车间自定义",
        "201-2-dr": "DR车间（已停用）",
        "other": "其他车间",
        "wastewater": "污水车间",
    }
    assert len(await _snapshot(registry)) == 5
    assert [row.code for row in await workshop.list_enabled(registry)] == [
        "201-2",
        "other",
        "wastewater",
    ]


async def test_existing_local_codes_are_not_duplicated(registry: AsyncSession) -> None:
    await _seed_original(registry)
    registry.add_all(
        [
            EquipmentWorkshop(code="local-mc", name="201二车间（MC）"),
            EquipmentWorkshop(code="local-dr", name="201二车间（DR）"),
            EquipmentWorkshop(code="power", name="动力部", feishu_chat_id="test-group"),
            EquipmentWorkshop(code="wastewater", name="污水处理站"),
        ]
    )
    await registry.flush()
    before = await _snapshot(registry)
    await _apply(registry, "upgrade")
    assert await _snapshot(registry) == before
