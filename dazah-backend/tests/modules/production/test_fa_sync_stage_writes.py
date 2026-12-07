"""FA 车间三个失败工段的写入回归（PostgreSQL）。"""

import re
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production import fa_feishu_scheduler as scheduler
from app.modules.production import fa_feishu_sync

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
                'SELECT "进料体积（kl）", "顶洗时长（min）", "收率", "活性炭品牌", '
                '"二次离心_顶洗次数", created_at '
                'FROM production.fa_decolor_centrifuge_records '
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
