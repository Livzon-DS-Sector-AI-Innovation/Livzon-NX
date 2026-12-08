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

from app.platform.identity.page_lifecycle import load_ledger


@pytest.mark.asyncio
@pytest.mark.parametrize("notice_edited", [False, True])
async def test_menu_migration_preserves_retired_identities_and_custom_settings(
    db_session: AsyncSession, notice_edited: bool
) -> None:
    path = (
        Path(__file__).parents[2]
        / "alembic/versions/2d6f4a8c1b73_reconcile_workbench_permission_menus.py"
    )
    spec = spec_from_file_location("workbench_permission_menu_migration", path)
    assert spec and spec.loader
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)

    ledger = load_ledger()["pages"]
    for key, route in migration._RETIRED_MENUS:
        assert (ledger[key]["status"], ledger[key]["route_path"]) == ("retired", route)

    schema = f"workbench_menu_test_{uuid4().hex}"
    connection = await db_session.connection()
    await connection.execute(sa.schema.CreateSchema(schema))
    connection = await connection.execution_options(
        schema_translate_map={"identity": schema}
    )
    menus = sa.Table(
        "menus", sa.MetaData(),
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
        "type": "menu", "name": "旧菜单", "status": "active", "is_deleted": False,
        "created_at": timestamp, "updated_at": timestamp,
        "created_by": None, "updated_by": None,
    }
    old_rows = [
        {**seed, "key": key, "route_path": route}
        for key, route in migration._RETIRED_MENUS
    ]
    unchanged = [
        {**seed, "key": "energy:ledger-overview", "route_path": "/energy"},
        {**seed, "key": "equipment:assets", "route_path": "/equipment/assets"},
        {**seed, "key": "equipment:custom", "route_path": "/equipment/custom"},
    ]
    notice = {
        **seed, "status": "disabled", "key": "admin:notice",
        "route_path": "/admin/notice", "name": "公告通知（开发中）",
        "updated_by": uuid4() if notice_edited else None,
    }
    await connection.execute(menus.insert(), [*old_rows, *unchanged, notice])

    def apply_migration(sync_connection: Connection) -> None:
        with Operations.context(MigrationContext.configure(sync_connection)):
            migration.upgrade()
            migration.upgrade()
            migration.downgrade()

    await connection.run_sync(apply_migration)
    rows = (await connection.execute(sa.select(menus))).mappings().all()
    by_key = {row["key"]: dict(row) for row in rows}
    for row in old_rows:
        assert by_key[row["key"]]["status"] == "disabled"
        assert by_key[row["key"]]["is_deleted"] is False
    for row in unchanged:
        assert by_key[row["key"]] == row
    updated_notice = by_key["admin:notice"]
    if notice_edited:
        assert updated_notice == notice
    else:
        assert updated_notice["status"] == "active"
        assert updated_notice["name"] == "公告通知"
