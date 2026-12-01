"""菌种排产解析与倒推 coverage。

解析：发酵排产月历模板（日期/种子罐/接种量行）→ 种子罐接种锚点，
双批号保持整体（MV-26098/099 不拆）、接种量提取、多月块、未知品种报错。
倒推（现场规则）：传斜面 = 接种前 13 天；配培养基 = 传斜面前 1 天；
配/传批次号 = 种子罐批号去 MV-26 前缀；种子罐接种行带接种量。
"""

from typing import Any

import pytest
from sqlalchemy import delete
from sqlalchemy import pool as sa_pool
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.modules.production.schedule_excel_models import ScheduleExcelArchive
from app.modules.production.seed_culture_schedule_models import SeedCultureScheduleTask
from app.modules.production.seed_culture_schedule_parser import (
    SeedScheduleParseError,
    parse_seed_culture_schedule,
)
from app.modules.production.seed_culture_schedule_service import (
    SeedCultureScheduleService,
)
from tests.db_safety import get_pytest_database_url

# 发酵排产月历模板（美伐 103，按归档真实结构构造；种子罐双批号不拆）
NOVEMBER_MV_ROWS: list[list[Any]] = [
    ["2026年11月01日～2026年11月30日103发酵美伐计划"],
    [None, "日期", 1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
    ["时间", "罐号"],
    ["种子罐", None, "MV-26098/099", None, "MV-26100", None, None, "MV-26114"],
    [None, None, "402B", None, "401B", None, "402B"],
    ["接种时间", None, None, "11:00", None, None, "11:00"],
    ["接种量", None, 440.0, None, 220.0, None, None],
    ["发酵罐", None, "MV-26007/008", None, None, None, None],
]


def _anchor_tuples(parsed: dict[str, Any]) -> list[tuple[str, list[str]]]:
    items: list[tuple[str, list[str]]] = []
    for block in parsed["blocks"]:
        for anchor in block["anchors"]:
            items.append((anchor["date"].isoformat(), anchor["batches"]))
    return items


def test_parse_keeps_double_batch_whole() -> None:
    parsed = parse_seed_culture_schedule(NOVEMBER_MV_ROWS)
    assert parsed["product_name"] == "美伐他汀"

    anchors = _anchor_tuples(parsed)
    # 双批号整体：MV-26098/099 不拆分
    assert ("2026-11-01", ["MV-26098/099"]) in anchors
    assert ("2026-11-03", ["MV-26100"]) in anchors
    assert ("2026-11-06", ["MV-26114"]) in anchors
    assert len(anchors) == 3


def test_parse_multiple_month_blocks() -> None:
    rows: list[list[Any]] = [
        ["2026年11月01日～2026年11月30日103发酵美伐计划"],
        [None, "日期", 1.0, 2.0, 3.0],
        ["种子罐", None, "MV-26098", None],
        ["2026年12月01日～2026年12月31日103发酵洛伐计划"],
        [None, "日期", 1.0, 2.0, 3.0],
        ["种子罐", None, "LV-26016", None],
    ]
    parsed = parse_seed_culture_schedule(rows)
    assert parsed["products"] == ["洛伐他汀", "美伐他汀"]
    assert [(b["month"], b["product_name"]) for b in parsed["blocks"]] == [
        (11, "美伐他汀"),
        (12, "洛伐他汀"),
    ]


def test_parse_rejects_unknown_product() -> None:
    rows = [
        ["2026年11月01日～2026年11月30日103发酵青霉素计划"],
        [None, "日期", 1.0, 2.0, 3.0],
        ["种子罐", "MV-26098", None, None],
    ]
    with pytest.raises(SeedScheduleParseError):
        parse_seed_culture_schedule(rows)


def test_parse_without_seed_row_yields_no_blocks() -> None:
    rows = [
        ["2026年11月01日～2026年11月30日103发酵美伐计划"],
        [None, "日期", 1.0, 2.0, 3.0],
        ["接种量", None, 400.0, None],
    ]
    parsed = parse_seed_culture_schedule(rows)
    assert parsed["blocks"] == []


async def test_generate_backfill_rules_and_keeps_done() -> None:
    """真实库：按现场规则倒推（传=接种-13、配=接种-14、批号去 MV-26 前缀、
    种子罐接种行带接种量）→ 打勾 → 再生成勾选保留。"""
    engine = create_async_engine(
        get_pytest_database_url(get_settings()),
        poolclass=sa_pool.NullPool,
    )
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session:
            archive = ScheduleExcelArchive(
                product_code="MV",
                file_name="103发酵美伐计划.xlsx",
                sheet_name="美伐工作计划",
                original_path="demo",
                rows=NOVEMBER_MV_ROWS,
                merges=[],
                col_widths=[],
                row_count=len(NOVEMBER_MV_ROWS),
                col_count=7,
            )
            session.add(archive)
            await session.commit()

            svc = SeedCultureScheduleService(session)
            result = await svc.generate_from_archive("美伐他汀")
            # 3 个锚点 × 3 行 = 9
            assert result["created"] == 9
            assert result["anchors"] == 3

            tasks = await svc.list_tasks("美伐他汀")

            def chain(batch_no: str):
                # 接种行批次号 MV 原样；配/传行批次号去 MV-26 前缀
                return [
                    t
                    for t in tasks
                    if t.batch_no in (batch_no, batch_no.removeprefix("MV-26"))
                ]

            # 双批号锚点：接种行批次号保持 MV 原样并带接种量；
            # 配/传批次号去 MV-26 前缀（098/099）
            double = chain("MV-26098/099")
            assert [
                (t.task_date.isoformat(), t.label, t.quantity) for t in double
            ] == [
                ("2026-10-18", "配培养基", None),
                ("2026-10-19", "传斜面", None),
                ("2026-11-01", "种子罐接种", 440.0),
            ]
            media_rows = [t for t in double if t.task_type == "media"]
            assert media_rows[0].batch_no == "098/099"
            transfer_rows = [t for t in double if t.task_type == "transfer"]
            assert transfer_rows[0].batch_no == "098/099"

            single = chain("MV-26100")
            assert [
                (t.task_date.isoformat(), t.label, t.quantity) for t in single
            ] == [
                ("2026-10-20", "配培养基", None),
                ("2026-10-21", "传斜面", None),
                ("2026-11-03", "种子罐接种", 220.0),
            ]

            # 清理
            await session.execute(delete(SeedCultureScheduleTask))
            await session.delete(archive)
            await session.commit()
    finally:
        await engine.dispose()


def test_supported_products_contains_mv() -> None:
    assert "美伐他汀" in SeedCultureScheduleService.supported_products()
