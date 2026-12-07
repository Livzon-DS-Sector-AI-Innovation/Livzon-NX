"""FA 车间三个失败工段的写入回归与脱色离心栏目迁移（PostgreSQL）。"""

import importlib.util
import re
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from types import ModuleType
from typing import Any
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production import fa_feishu_scheduler as scheduler
from app.modules.production import fa_feishu_sync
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

_SIMPLE_STAGES = {
    "intermediate": (
        "fa_intermediate_records",
        [
            [
                "2026/11/27", "100", "10", "20", "5", "4", "300", "30", "400",
                "430", "50", "12", "3", "200", "215",
            ]
        ],
    ),
    "mother_liquor": (
        "fa_mother_liquor_records",
        [["2026年11月27日", "FA-26301", "12.5", "10", "15.5", "3.2", "7.1", ""]],
    ),
}


def _migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("fa_centrifuge_columns", _MIGRATION)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(conn: sa.Connection, migration: ModuleType, direction: str) -> None:
    with Operations.context(MigrationContext.configure(conn)):
        getattr(migration, direction)()


def _patch_sheet_source(
    monkeypatch: pytest.MonkeyPatch, rows: Sequence[Sequence[str]]
) -> None:
    async def read_sheet(**_: Any) -> list[list[str]]:
        return [list(row) for row in rows]

    async def config(_: Any) -> dict[str, str]:
        return {
            "spreadsheet_token": "demo-sheet",
            "app_id": "demo-app",
            "app_secret": "demo-secret",
        }

    @asynccontextmanager
    async def keep_transaction(_: Any, __: str) -> AsyncIterator[None]:
        # 不提交：写入留在测试事务里，随夹具回滚
        yield

    monkeypatch.setattr(scheduler, "read_text_sheet", read_sheet)
    monkeypatch.setattr(scheduler, "_get_fa_spreadsheet_config", config)
    monkeypatch.setattr(scheduler, "sheet_sync_transaction", keep_transaction)


async def test_sub_batch_upsert_supplies_primary_key(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """子批表主键没有数据库默认值，手写 upsert 必须自带 id。"""
    tank = f"FA-EX{uuid4().int % 10**9:09d}"

    async def read_sheet(**_: Any) -> list[list[str]]:
        return [
            [
                "12月27日", tank, "", "120", "15.5", "1860", "1860",
                "8.5", "10", "20", "0.5", "1800", "95%",
            ],
            ["", "", f"{tank}C", "60", "15.5", "930", "", "", "", "", "", "", ""],
        ]

    monkeypatch.setattr(fa_feishu_sync, "read_text_sheet", read_sheet)
    credentials = ("demo-sheet", "demo-app", "demo-secret")
    lookup = text(
        'SELECT id FROM production.fa_fermentation_sub_batches '
        'WHERE "父发酵罐号" = :tank'
    )

    stats = await fa_feishu_sync.sync_fermentation(db_session, *credentials)

    assert stats["sub_batches"] == 1
    sub_batch_id = await db_session.scalar(lookup, {"tank": tank})
    assert sub_batch_id is not None
    assert re.fullmatch(r"[0-9a-f]{32}", sub_batch_id)

    # 同一子批再次同步走冲突更新，主键保持不变
    await fa_feishu_sync.sync_fermentation(db_session, *credentials)
    ids = list((await db_session.scalars(lookup, {"tank": tank})).all())
    assert ids == [sub_batch_id]


@pytest.mark.parametrize("stage", sorted(_SIMPLE_STAGES))
async def test_simple_stage_rows_always_carry_timestamps(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    """中间体表的时间戳非空且无默认值，整表重写必须自带时间戳。"""
    table, rows = _SIMPLE_STAGES[stage]
    _patch_sheet_source(monkeypatch, rows)

    stats = await scheduler.run_fa_sync([stage], db_session)

    assert stats == {stage: {"rows": 1}}
    count, oldest = (
        await db_session.execute(
            text(f"SELECT count(*), min(created_at) FROM production.{table}")
        )
    ).one()
    assert count == 1
    assert oldest is not None


async def test_decolor_centrifuge_stage_writes_current_ledger_columns(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """同步写入的是现行栏目，表结构必须已由迁移换成同一组列。"""
    _patch_sheet_source(
        monkeypatch,
        [
            [
                "", "FA-26313-1", "12.5", "11", "3min40s", "25", "0.8", "10", "7.2",
                "15.5", "155", "20", "品牌A", "14.9", "98", "0.5", "80", "0.9613",
                "FA-26313-9", "18.5", "3",
            ],
            ["2026.11.27"],
        ],
    )

    stats = await scheduler.run_fa_sync(["decolor_centrifuge"], db_session)

    assert stats["decolor_centrifuge"].get("error") is None
    row = (
        await db_session.execute(
            text(
                f'SELECT "进料体积（kl）", "顶洗时长（min）", "收率", "活性炭品牌", '
                f'"二次离心_顶洗次数", created_at FROM production.{_TABLE} '
                'WHERE "批号" = :batch'
            ),
            {"batch": "FA-26313-1"},
        )
    ).one()
    assert row[0] == pytest.approx(12.5)
    assert row[1] == pytest.approx(3.67)
    assert (row[2], row[3]) == ("0.9613", "品牌A")
    assert row[4] == pytest.approx(3)
    assert row[5] is not None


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
