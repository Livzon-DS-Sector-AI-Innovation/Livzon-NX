"""Verify that rollback preserves unprocessed Feishu change receipts."""

import importlib.util
from pathlib import Path
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.ext.asyncio import AsyncSession


async def test_downgrade_requires_no_pending_receipts(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = (
        Path(__file__).parents[3]
        / "alembic/versions/411016814cdf_persist_production_feishu_change_.py"
    )
    spec = importlib.util.spec_from_file_location("feishu_sync_event_migration", path)
    assert spec and spec.loader
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    schema = f"feishu_receipts_test_{uuid4().hex}"
    monkeypatch.setattr(migration, "_SCHEMA", schema)
    await db_session.execute(sa.schema.CreateSchema(schema))
    await db_session.execute(
        sa.text(
            f"CREATE TABLE {schema}.production_feishu_configs (id uuid PRIMARY KEY)"
        )
    )
    config_id = uuid4()
    await db_session.execute(
        sa.text(f"INSERT INTO {schema}.production_feishu_configs VALUES (:id)"),
        {"id": config_id},
    )
    connection = await db_session.connection()

    def run(conn: sa.Connection, direction: str) -> None:
        with Operations.context(MigrationContext.configure(conn)):
            getattr(migration, direction)()

    await connection.run_sync(run, "upgrade")
    await db_session.execute(
        sa.text(f"""
            INSERT INTO {schema}.feishu_sync_events (config_id, event_key, source_key)
            VALUES (:id, 'demo-event', 'demo-source')
        """),
        {"id": config_id},
    )

    with pytest.raises(sa.exc.DBAPIError, match="Pending production Feishu events"):
        async with connection.begin_nested():
            await connection.run_sync(run, "downgrade")

    await db_session.execute(
        sa.text(f"UPDATE {schema}.feishu_sync_events SET completed_at = now()")
    )
    await connection.run_sync(run, "downgrade")
    remaining_tables = await connection.run_sync(
        lambda conn: sa.inspect(conn).get_table_names(schema=schema)
    )
    assert remaining_tables == ["production_feishu_configs"]
