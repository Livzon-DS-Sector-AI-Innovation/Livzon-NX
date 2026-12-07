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
async def test_retire_energy_entry_keeps_reports_and_archive_identity(
    db_session: AsyncSession,
) -> None:
    path = (
        Path(__file__).parents[2]
        / "alembic/versions/4a78c37fb128_retire_energy_entry_menu.py"
    )
    spec = spec_from_file_location("energy_entry_menu_migration", path)
    assert spec and spec.loader
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert load_ledger()["pages"]["energy:entry"]["status"] == "retired"

    schema = f"energy_entry_menu_test_{uuid4().hex}"
    connection = await db_session.connection()
    await connection.execute(sa.schema.CreateSchema(schema))
    connection = await connection.execution_options(
        schema_translate_map={"identity": schema}
    )
    menus = sa.Table(
        "menus",
        sa.MetaData(),
        sa.Column("key", sa.String, primary_key=True),
        sa.Column("route_path", sa.String),
        sa.Column("type", sa.String),
        sa.Column("status", sa.String),
        sa.Column("is_deleted", sa.Boolean),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
        schema="identity",
    )
    await connection.run_sync(menus.create)
    seed = {"type": "menu", "status": "active", "is_deleted": False}
    await connection.execute(
        menus.insert(),
        [
            {**seed, "key": "energy:entry", "route_path": "/energy/entry"},
            {**seed, "key": "energy:reports", "route_path": "/energy/reports"},
        ],
    )

    def apply_migration(sync_connection: Connection) -> None:
        with Operations.context(MigrationContext.configure(sync_connection)):
            migration.upgrade()
            migration.upgrade()
            migration.downgrade()

    await connection.run_sync(apply_migration)
    rows = (await connection.execute(sa.select(menus))).mappings().all()
    status = {row["key"]: (row["status"], row["is_deleted"]) for row in rows}
    assert status == {
        "energy:entry": ("disabled", False),
        "energy:reports": ("active", False),
    }
