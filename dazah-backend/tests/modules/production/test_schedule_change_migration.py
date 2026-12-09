"""排产变动记录表迁移在 PostgreSQL 上的升级 / 降级验证。"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production.schedule_change_models import ScheduleChangeEvent

_MIGRATION = (
    Path(__file__).parents[3]
    / "alembic/versions/e5f3a7c9d1b2_schedule_change_events.py"
)
_TABLE = "schedule_change_events"


def _migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("schedule_change_events", _MIGRATION)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(conn: sa.Connection, migration: ModuleType, direction: str) -> None:
    with Operations.context(MigrationContext.configure(conn)):
        getattr(migration, direction)()


def _table_exists(conn: sa.Connection, schema: str) -> bool:
    return sa.inspect(conn).has_table(_TABLE, schema=schema)


async def test_change_events_migration_creates_and_reverses(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """建表与模型列一致；存档被物理删除时变动记录随之删除；可降级也可再次升级。"""
    module = _migration()
    schema = f"change_events_test_{uuid4().hex}"
    monkeypatch.setattr(module, "_SCHEMA", schema)
    connection = await db_session.connection()
    try:
        await db_session.execute(sa.schema.CreateSchema(schema))
        # 变动记录外键指向存档表：测试 schema 里建一张只有主键的最小存档表
        await db_session.execute(
            sa.text(
                f"CREATE TABLE {schema}.schedule_excel_archives (id uuid PRIMARY KEY)"
            )
        )

        await connection.run_sync(_run, module, "upgrade")
        assert await connection.run_sync(_table_exists, schema)

        def inspect(conn: sa.Connection) -> tuple[dict[str, bool], set[str]]:
            columns = {
                item["name"]: bool(item["nullable"])
                for item in sa.inspect(conn).get_columns(_TABLE, schema=schema)
            }
            indexes = {
                item["name"]
                for item in sa.inspect(conn).get_indexes(_TABLE, schema=schema)
            }
            return columns, indexes

        columns, indexes = await connection.run_sync(inspect)
        # 与 ORM 模型保持一致，迁移后不产生新的模型漂移
        # （dismissed_at / dismissed_by 由后一次迁移 b7d4e9c2a1f5 才加）
        assert set(columns) == {
            column.name for column in ScheduleChangeEvent.__table__.columns
        } - {"dismissed_at", "dismissed_by"}
        assert columns["source_archive_id"] is False
        assert "ix_schedule_change_events_product_date" in indexes

        archive_id = uuid4()
        await db_session.execute(
            sa.text(f"INSERT INTO {schema}.schedule_excel_archives (id) VALUES (:id)"),
            {"id": archive_id},
        )
        await db_session.execute(
            sa.text(f"""
            INSERT INTO {schema}.{_TABLE}
                (id, product_code, event_date, stage, batch_no, change_kind,
                 source_archive_id)
            VALUES ('33333333-3333-4333-8333-333333333333', 'FA', '2026-12-05',
                    'ferment', 'FA26314', 'removed', :archive_id)
            """),
            {"archive_id": archive_id},
        )
        # 存档被物理删除时，它的变动记录一并删除，不会因外键挡住清理
        await db_session.execute(
            sa.text(f"DELETE FROM {schema}.schedule_excel_archives WHERE id = :id"),
            {"id": archive_id},
        )
        remaining = await db_session.scalar(
            sa.text(f"SELECT count(*) FROM {schema}.{_TABLE}")
        )
        assert remaining == 0

        await connection.run_sync(_run, module, "downgrade")
        assert not await connection.run_sync(_table_exists, schema)

        await connection.run_sync(_run, module, "upgrade")
        assert await connection.run_sync(_table_exists, schema)
    finally:
        await db_session.rollback()
        # 在事务之外清掉测试 schema，不留残余
        await db_session.execute(sa.text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        await db_session.commit()
