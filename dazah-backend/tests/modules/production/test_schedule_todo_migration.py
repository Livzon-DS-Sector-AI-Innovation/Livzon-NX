"""排产待处理事项（备注标识 / 不用处理标记 / 备注忽略记录）迁移的升级 / 降级验证。"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production.schedule_note_models import ScheduleNoteDismissal

_MIGRATION = (
    Path(__file__).parents[3] / "alembic/versions/b7d4e9c2a1f5_schedule_todos.py"
)
_ANOMALY_TABLE = "schedule_anomaly_records"
_CHANGE_TABLE = "schedule_change_events"
_DISMISSAL_TABLE = "schedule_note_dismissals"


def _migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("schedule_todos", _MIGRATION)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(conn: sa.Connection, migration: ModuleType, direction: str) -> None:
    with Operations.context(MigrationContext.configure(conn)):
        getattr(migration, direction)()


def _columns(conn: sa.Connection, table: str, schema: str) -> dict[str, bool]:
    return {
        item["name"]: bool(item["nullable"])
        for item in sa.inspect(conn).get_columns(table, schema=schema)
    }


def _indexes(conn: sa.Connection, table: str, schema: str) -> set[str]:
    return {item["name"] for item in sa.inspect(conn).get_indexes(table, schema=schema)}


async def test_todo_migration_adds_tracking_columns_and_reverses(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """加列、建索引、建忽略记录表；同一产品同一条备注只能忽略一次；可降级可再升级。"""
    module = _migration()
    schema = f"schedule_todo_test_{uuid4().hex}"
    monkeypatch.setattr(module, "_SCHEMA", schema)
    connection = await db_session.connection()
    try:
        await db_session.execute(sa.schema.CreateSchema(schema))
        # 升级前的两张表：只建迁移会动到的列
        await db_session.execute(
            sa.text(f"""
            CREATE TABLE {schema}.{_ANOMALY_TABLE} (
                id uuid PRIMARY KEY, product_code varchar(32) NOT NULL,
                event_date date NOT NULL
            )
            """)
        )
        await db_session.execute(
            sa.text(f"""
            CREATE TABLE {schema}.{_CHANGE_TABLE} (
                id uuid PRIMARY KEY, product_code varchar(32) NOT NULL,
                event_date date NOT NULL, stage varchar(16) NOT NULL,
                batch_no varchar(64) NOT NULL, change_kind varchar(16) NOT NULL
            )
            """)
        )

        await connection.run_sync(_run, module, "upgrade")

        anomaly_columns = await connection.run_sync(_columns, _ANOMALY_TABLE, schema)
        change_columns = await connection.run_sync(_columns, _CHANGE_TABLE, schema)
        assert anomaly_columns["note_key"] is True
        assert (await connection.run_sync(_indexes, _ANOMALY_TABLE, schema)) == {
            "ix_schedule_anomaly_records_note_key"
        }
        assert change_columns["dismissed_at"] is True
        assert change_columns["dismissed_by"] is True

        def inspect_dismissals(
            conn: sa.Connection,
        ) -> tuple[dict[str, bool], set[str], set[str]]:
            inspector = sa.inspect(conn)
            uniques = {
                item["name"]
                for item in inspector.get_unique_constraints(
                    _DISMISSAL_TABLE, schema=schema
                )
            }
            referenced = {
                column
                for item in inspector.get_foreign_keys(_DISMISSAL_TABLE, schema=schema)
                for column in item["constrained_columns"]
            }
            return (
                _columns(conn, _DISMISSAL_TABLE, schema),
                uniques,
                referenced,
            )

        columns, uniques, referenced = await connection.run_sync(inspect_dismissals)
        # 与 ORM 模型保持一致，迁移后不产生新的模型漂移
        assert set(columns) == {
            column.name for column in ScheduleNoteDismissal.__table__.columns
        }
        assert "uq_schedule_note_dismissals_product_note" in uniques
        assert {"created_by", "updated_by"} <= referenced

        def dismissed_by_target(conn: sa.Connection) -> tuple[str | None, str | None]:
            # 「不用处理」标记人指向用户表
            key = sa.inspect(conn).get_foreign_keys(_CHANGE_TABLE, schema=schema)[0]
            return key["referred_schema"], key["referred_table"]

        assert await connection.run_sync(dismissed_by_target) == ("identity", "users")

        insert = sa.text(
            f"INSERT INTO {schema}.{_DISMISSAL_TABLE} "
            "(id, product_code, note_key, note_text) "
            "VALUES (:id, :product, :key, :text)"
        )
        note = {
            "id": uuid4(),
            "product": "FA",
            "key": "a" * 32,
            "text": "303A异常，5号减一批查罐",
        }
        await db_session.execute(insert, note)
        # 同一产品里同一条备注只记一次忽略
        with pytest.raises(IntegrityError):
            async with db_session.begin_nested():
                await db_session.execute(insert, {**note, "id": uuid4()})
        # 不同产品的同一句话各算各的
        await db_session.execute(insert, {**note, "id": uuid4(), "product": "DR"})

        await connection.run_sync(_run, module, "downgrade")

        assert not await connection.run_sync(
            lambda conn: sa.inspect(conn).has_table(_DISMISSAL_TABLE, schema=schema)
        )
        assert (await connection.run_sync(_columns, _ANOMALY_TABLE, schema)) == {
            "id": False,
            "product_code": False,
            "event_date": False,
        }
        assert (await connection.run_sync(_columns, _CHANGE_TABLE, schema)) == {
            "id": False,
            "product_code": False,
            "event_date": False,
            "stage": False,
            "batch_no": False,
            "change_kind": False,
        }

        await connection.run_sync(_run, module, "upgrade")
        assert "note_key" in await connection.run_sync(_columns, _ANOMALY_TABLE, schema)
    finally:
        await db_session.rollback()
        # 在事务之外清掉测试 schema，不留残余
        await db_session.execute(sa.text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        await db_session.commit()
