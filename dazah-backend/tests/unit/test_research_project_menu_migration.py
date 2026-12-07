from datetime import UTC, datetime
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("changes", "activates"),
    [
        ({}, True),
        ({"is_deleted": True}, False),
        ({"route_path": "/rd/custom"}, False),
        ({"name": "自定义项目入口"}, False),
        ({"updated_by": uuid4()}, False),
        ({"updated_at": datetime(2026, 1, 2, tzinfo=UTC)}, False),
    ],
)
async def test_activate_only_untouched_research_menu(
    db_session: AsyncSession, changes: dict[str, object], activates: bool
) -> None:
    path = (
        Path(__file__).parents[2]
        / "alembic/versions/ad73c4f291b0_activate_research_project_menu.py"
    )
    spec = spec_from_file_location("activate_research_project_menu", path)
    assert spec and spec.loader
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)

    schema = f"research_menu_test_{uuid4().hex}"
    connection = await db_session.connection()
    await connection.execute(sa.schema.CreateSchema(schema))
    connection = await connection.execution_options(
        schema_translate_map={"identity": schema}
    )
    menus = sa.Table(
        "menus",
        sa.MetaData(),
        sa.Column("key", sa.String, primary_key=True),
        sa.Column("name", sa.String),
        sa.Column("type", sa.String),
        sa.Column("route_path", sa.String),
        sa.Column("status", sa.String),
        sa.Column("is_deleted", sa.Boolean),
        sa.Column("created_at", sa.DateTime(timezone=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
        sa.Column("created_by", sa.Uuid),
        sa.Column("updated_by", sa.Uuid),
        schema="identity",
    )
    await connection.run_sync(menus.create)
    timestamp = datetime(2026, 1, 1, tzinfo=UTC)
    seed = {
        "key": "rd:projects",
        "name": "研发项目（开发中）",
        "type": "menu",
        "route_path": "/rd/projects",
        "status": "disabled",
        "is_deleted": False,
        "created_at": timestamp,
        "updated_at": timestamp,
        "created_by": None,
        "updated_by": None,
    }
    tested = {**seed, **changes}
    other = {
        **seed,
        "key": "rd:process-validation",
        "route_path": "/rd/process-validation",
    }
    await connection.execute(menus.insert(), [tested, other])

    def apply_migration(sync_connection: Connection) -> None:
        with Operations.context(MigrationContext.configure(sync_connection)):
            migration.upgrade()
            migration.upgrade()
            migration.downgrade()

    await connection.run_sync(apply_migration)
    records = (await connection.execute(sa.select(menus))).mappings().all()
    by_key = {row["key"]: dict(row) for row in records}
    assert by_key[other["key"]] == other
    if activates:
        assert by_key["rd:projects"]["status"] == "active"
        assert by_key["rd:projects"]["name"] == "研发项目"
        assert by_key["rd:projects"]["updated_at"] > timestamp
    else:
        assert by_key["rd:projects"] == tested
