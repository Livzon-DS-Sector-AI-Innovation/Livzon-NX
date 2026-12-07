"""脱色离心栏目迁移在 PostgreSQL 上的升级 / 降级验证。"""

import importlib.util
from pathlib import Path
from types import ModuleType
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production.fa_models import FaDecolorCentrifugeRecord

_MIGRATION = (
    Path(__file__).parents[3]
    / "alembic/versions/d4e7a1c9b3f6_replace_fa_decolor_centrifuge_columns.py"
)
_TABLE = "fa_decolor_centrifuge_records"

# 飞书「脱色离心台账」现行栏目（日期、批号之外）
_CURRENT_COLUMNS = (
    "进料体积（kl）",
    "出料体积（kl）",
    "顶洗时长（min）",
    "甩料车数",
    "水分（%）",
    "体积（kl）",
    "炭脱PH",
    "炭前真实含量（g/L）",
    "炭前总量",
    "活性炭用量（kg)",
    "活性炭品牌",
    "炭后真实含量(g/L）",
    "透光（%）",
    "亚硫酸氢钠（kg）",
    "顶洗时长（min)2",
    "收率",
    "二次离心_批号",
    "二次离心_甩料车数",
    "二次离心_顶洗次数",
)

# 2026-08 建表时的旧栏目
_LEGACY_COLUMNS = (
    ("体积（kl）", "double precision"),
    ("含量（g/L）", "double precision"),
    ("电导（us/cm)", "double precision"),
    ("掺后电导碳脱（us/cm)", "double precision"),
    ("混合含量(g/L）", "double precision"),
    ("体积（kl）2", "double precision"),
    ("含量（g/L）2", "double precision"),
    ("电导（us/cm)2", "double precision"),
    ("活性炭用量（kg)", "double precision"),
    ("炭后含量(g/L）", "double precision"),
    ("湿重(kg）", "double precision"),
    ("含量", "double precision"),
    ("产品量(kg）", "double precision"),
    ("损失收率", "varchar(32)"),
    ("备注", "varchar(64)"),
)


def _migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("fa_centrifuge_columns", _MIGRATION)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(conn: sa.Connection, migration: ModuleType, direction: str) -> None:
    with Operations.context(MigrationContext.configure(conn)):
        getattr(migration, direction)()


async def test_decolor_centrifuge_migration_swaps_columns_and_reverses(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """迁移把旧栏目换成现行栏目，行保留，可降级也可再次升级。"""
    module = _migration()
    schema = f"fa_centrifuge_test_{uuid4().hex}"
    monkeypatch.setattr(module, "_SCHEMA", schema)
    connection = await db_session.connection()
    await db_session.execute(sa.schema.CreateSchema(schema))
    legacy_ddl = ",\n".join(
        f'"{name}" {data_type}' for name, data_type in _LEGACY_COLUMNS
    )
    await db_session.execute(
        sa.text(f"""
        CREATE TABLE {schema}.{_TABLE} (
            id varchar(16) PRIMARY KEY,
            "日期" date,
            "批号" varchar(64),
            {legacy_ddl},
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """)
    )
    await db_session.execute(
        sa.text(f"""
        INSERT INTO {schema}.{_TABLE} (id, "日期", "批号", "体积（kl）")
        VALUES ('r00001', '2026-08-01', 'FA-25301-1', 12.5)
        """)
    )

    async def column_names() -> set[str]:
        def inspect(conn: sa.Connection) -> list[str]:
            return [
                item["name"]
                for item in sa.inspect(conn).get_columns(_TABLE, schema=schema)
            ]

        return set(await connection.run_sync(inspect))

    async def kept_rows() -> list[tuple[str, str]]:
        rows = await db_session.execute(
            sa.text(f'SELECT id, "批号" FROM {schema}.{_TABLE}')
        )
        return list(rows.tuples().all())

    await connection.run_sync(_run, module, "upgrade")
    migrated = await column_names()
    assert migrated == {
        "id",
        "日期",
        "批号",
        *_CURRENT_COLUMNS,
        "created_at",
        "updated_at",
    }
    assert await kept_rows() == [("r00001", "FA-25301-1")]
    # 与 ORM 模型保持一致，迁移后不产生新的模型漂移
    assert {column.name for column in FaDecolorCentrifugeRecord.__table__.columns} == (
        migrated
    )

    await connection.run_sync(_run, module, "downgrade")
    assert await column_names() == {
        "id",
        "日期",
        "批号",
        *(name for name, _ in _LEGACY_COLUMNS),
        "created_at",
        "updated_at",
    }
    assert await kept_rows() == [("r00001", "FA-25301-1")]

    await connection.run_sync(_run, module, "upgrade")
    assert await column_names() == migrated
