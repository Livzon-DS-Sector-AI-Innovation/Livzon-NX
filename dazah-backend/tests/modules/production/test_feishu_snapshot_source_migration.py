"""Verify schema changes and the conservative legacy-source rule in PostgreSQL."""

import importlib.util
from pathlib import Path
from types import ModuleType
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production.feishu_snapshot_sync import snapshot_source_key
from app.modules.production.production_feishu_models import ProductionFeishuConfig
from app.shared.base_model import Base

_MIGRATION = (
    Path(__file__).parents[3]
    / "alembic/versions/056856e47708_scope_production_snapshot_records_to_.py"
)


def _migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "production_snapshot_source", _MIGRATION
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(conn: sa.Connection, migration: ModuleType, direction: str) -> None:
    with Operations.context(MigrationContext.configure(conn)):
        getattr(migration, direction)()


def test_snapshot_source_migration_covers_all_owning_models() -> None:
    tables = {
        table.name
        for table in Base.metadata.tables.values()
        if table.schema == "production" and "feishu_source_key" in table.c
    }
    assert tables == {table for table, _ in _migration()._TARGETS.values()}
    assert len(tables) == 15
    for table_name in tables:
        table = Base.metadata.tables[f"production.{table_name}"]
        indexes = {index.name: index for index in table.indexes}
        scoped = indexes[f"uq_{table_name}_feishu_source_record"]
        assert (
            scoped.unique and scoped.dialect_options["postgresql"]["nulls_not_distinct"]
        )
        assert [column.name for column in scoped.columns] == [
            "feishu_source_key",
            "feishu_record_id",
        ]


async def test_migration_keeps_legacy_rows_and_locks_legacy_candidate_at_upgrade(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _migration()
    schema = f"snapshot_source_test_{uuid4().hex}"
    monkeypatch.setattr(module, "_SCHEMA", schema)
    connection = await db_session.connection()
    await db_session.execute(sa.schema.CreateSchema(schema))
    await db_session.execute(
        sa.text(f"""
        CREATE TABLE {schema}.production_feishu_configs (
            id integer PRIMARY KEY, sync_target text NOT NULL, app_id text NOT NULL,
            bitable_app_token text NOT NULL, table_id text NOT NULL
        )
        """)
    )
    await db_session.execute(
        sa.text(f"""
        INSERT INTO {schema}.production_feishu_configs VALUES
            (1, 'pack', '应用示例', 'demo-base', 'same'),
            (2, 'pack', '应用示例', 'demo-base', 'same'),
            (3, 'filter1', 'demo-app', 'demo-base', 'source-a'),
            (4, 'filter1', 'demo-app', 'demo-base', 'source-b')
        """)
    )
    metadata = sa.MetaData()
    for table, index in module._TARGETS.values():
        sa.Table(
            table,
            metadata,
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("feishu_record_id", sa.String(64)),
            sa.UniqueConstraint(
                "feishu_record_id", name=f"{table}_feishu_record_id_key"
            ),
            sa.Index(index, "feishu_record_id", unique=True),
            schema=schema,
        )
    await connection.run_sync(metadata.create_all)
    await db_session.execute(
        sa.text(f"INSERT INTO {schema}.pack VALUES (1, 'demo-id')")
    )

    await connection.run_sync(_run, module, "upgrade")

    key = snapshot_source_key(
        ProductionFeishuConfig(
            app_id="应用示例", bitable_app_token="demo-base", table_id="same"
        )
    )
    keys = await db_session.execute(
        sa.text(f"""
        SELECT id, legacy_snapshot_source_key FROM {schema}.production_feishu_configs
        ORDER BY id
        """)
    )
    assert keys.all() == [(1, key), (2, key), (3, None), (4, None)]
    rows = await db_session.execute(sa.text(f"SELECT * FROM {schema}.pack"))
    assert rows.all() == [(1, "demo-id", None)]

    with pytest.raises(
        sa.exc.DBAPIError, match="multiple sources have the same record ID"
    ):
        async with db_session.begin_nested():
            await db_session.execute(
                sa.text(f"""
                INSERT INTO {schema}.pack (id, feishu_record_id, feishu_source_key)
                VALUES (2, 'demo-id', 'owner-a'), (3, 'demo-id', 'owner-b')
                """)
            )
            await connection.run_sync(_run, module, "downgrade")

    await connection.run_sync(_run, module, "downgrade")
    rows = await db_session.execute(sa.text(f"SELECT * FROM {schema}.pack"))
    assert rows.all() == [(1, "demo-id")]
    with pytest.raises(sa.exc.IntegrityError):
        async with db_session.begin_nested():
            await db_session.execute(
                sa.text(f"INSERT INTO {schema}.pack VALUES (2, 'demo-id')")
            )
