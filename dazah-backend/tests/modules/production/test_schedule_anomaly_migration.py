"""排产异常记录迁移在 PostgreSQL 上的升级 / 降级验证。"""

import importlib.util
from pathlib import Path
from types import ModuleType
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production.schedule_anomaly_models import ScheduleAnomalyRecord

_MIGRATION = (
    Path(__file__).parents[3]
    / "alembic/versions/c8d2f4a6b1e3_schedule_anomaly_date_first_void.py"
)
_TABLE = "schedule_anomaly_records"

# 2026-11 建表时的列（批号必填，没有阶段与作废信息）
_LEGACY_COLUMNS = (
    "id",
    "product_code",
    "batch_no",
    "tank_no",
    "anomaly_type",
    "event_date",
    "reason",
    "remark",
    "created_at",
    "updated_at",
    "created_by",
    "updated_by",
    "is_deleted",
)
_NEW_COLUMNS = ("stage", "voided_at", "void_reason")


def _migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("anomaly_date_first_void", _MIGRATION)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(conn: sa.Connection, migration: ModuleType, direction: str) -> None:
    with Operations.context(MigrationContext.configure(conn)):
        getattr(migration, direction)()


async def test_anomaly_migration_relaxes_batch_and_reverses(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """批号改为可空并新增阶段/作废列；行保留，可降级也可再次升级。"""
    module = _migration()
    schema = f"anomaly_void_test_{uuid4().hex}"
    monkeypatch.setattr(module, "_SCHEMA", schema)
    connection = await db_session.connection()
    await db_session.execute(sa.schema.CreateSchema(schema))
    await db_session.execute(
        sa.text(f"""
        CREATE TABLE {schema}.{_TABLE} (
            id uuid PRIMARY KEY,
            product_code varchar(32) NOT NULL DEFAULT 'FA',
            batch_no varchar(64) NOT NULL,
            tank_no varchar(64),
            anomaly_type varchar(24) NOT NULL,
            event_date date NOT NULL,
            reason varchar(255) NOT NULL,
            remark varchar(255),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            created_by uuid,
            updated_by uuid,
            is_deleted boolean NOT NULL DEFAULT false
        )
        """)
    )
    await db_session.execute(
        sa.text(f"""
        INSERT INTO {schema}.{_TABLE}
            (id, product_code, batch_no, anomaly_type, event_date, reason)
        VALUES ('11111111-1111-4111-8111-111111111111', 'FA', 'FA26314',
                'reduced', '2026-11-28', '罐体检查')
        """)
    )

    async def column_facts() -> dict[str, bool]:
        def inspect(conn: sa.Connection) -> dict[str, bool]:
            return {
                item["name"]: bool(item["nullable"])
                for item in sa.inspect(conn).get_columns(_TABLE, schema=schema)
            }

        return dict(await connection.run_sync(inspect))

    async def batch_values() -> list[str | None]:
        rows = await db_session.execute(
            sa.text(f"SELECT batch_no FROM {schema}.{_TABLE} ORDER BY id")
        )
        return [value for (value,) in rows.tuples().all()]

    await connection.run_sync(_run, module, "upgrade")
    migrated = await column_facts()
    assert set(migrated) == {*(_LEGACY_COLUMNS), *_NEW_COLUMNS}
    assert migrated["batch_no"] is True
    assert await batch_values() == ["FA26314"]
    # 与 ORM 模型保持一致，迁移后不产生新的模型漂移
    # （note_key 由后一次迁移 b7d4e9c2a1f5 才加）
    assert {
        column.name for column in ScheduleAnomalyRecord.__table__.columns
    } - {"note_key"} == set(migrated)
    # 升级后可以写入按日期登记、不填批号且带作废信息的记录
    await db_session.execute(
        sa.text(f"""
        INSERT INTO {schema}.{_TABLE}
            (id, product_code, batch_no, tank_no, stage, anomaly_type, event_date,
             reason, voided_at, void_reason)
        VALUES ('22222222-2222-4222-8222-222222222222', 'FA', NULL,
                '202A', 'seed', 'contamination', '2026-12-05', '种子镜检染菌',
                now(), '登记重复')
        """)
    )

    await connection.run_sync(_run, module, "downgrade")
    downgraded = await column_facts()
    assert set(downgraded) == set(_LEGACY_COLUMNS)
    assert downgraded["batch_no"] is False
    # 两条记录都保留；未填批号的那条回填为空串而不是被清理
    assert await batch_values() == ["FA26314", ""]

    await connection.run_sync(_run, module, "upgrade")
    assert set(await column_facts()) == {*(_LEGACY_COLUMNS), *_NEW_COLUMNS}
