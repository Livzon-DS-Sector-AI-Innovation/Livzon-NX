"""菌种排产解析与倒推 coverage。

解析：发酵排产月历模板（日期/种子罐/接种时间…行）→ 种子罐接种锚点，
含复合批号拆分、多月块、未知品种报错、无种子罐行。
倒推：真实测试库上 generate（锚点 → 配培养基/传斜面/种子罐接种三行，
勾选保留）→ 清单 → 打勾 → 再生成。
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

# 发酵排产月历模板（美伐 103，按归档真实结构构造，截取 6 天）
NOVEMBER_MV_ROWS: list[list[Any]] = [
    ["2026年11月01日～2026年11月30日103发酵美伐计划"],
    [None, "日期", 1.0, 2.0, 3.0, 4.0, None, 6.0],
    ["时间", "罐号"],
    ["种子罐", None, "MV-26098/099", None, "MV-26100", None, None, "MV-26101"],
    [None, None, "402B", None, "401B", None, None, "402B"],
    ["接种时间", None, None, "11:00", None, None, "11:00"],
    ["接种量", None, None, 400.0, None, None, 220.0],
    ["发酵罐", None, "MV-26007/008", None, None, None, None],
    ["移种", None, "16:00:00"],
]


def _anchor_tuples(parsed: dict[str, Any]) -> list[tuple[str, list[str]]]:
    items: list[tuple[str, list[str]]] = []
    for block in parsed["blocks"]:
        for anchor in block["anchors"]:
            items.append((anchor["date"].isoformat(), anchor["batches"]))
    return items


def test_parse_november_mv_template() -> None:
    parsed = parse_seed_culture_schedule(NOVEMBER_MV_ROWS)
    assert parsed["product_name"] == "美伐他汀"

    anchors = _anchor_tuples(parsed)
    # 复合批号拆分：MV-26098/099 → 26098、26099，日期对齐「日期」表头列
    assert ("2026-11-01", ["MV-26098", "MV-26099"]) in anchors
    assert ("2026-11-03", ["MV-26100"]) in anchors
    assert ("2026-11-06", ["MV-26101"]) in anchors
    assert len(anchors) == 3


def test_parse_multiple_month_blocks() -> None:
    # 他汀转产文件：美伐/洛伐月块混排，每块各带品种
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
    anchors = _anchor_tuples(parsed)
    assert ("2026-11-01", ["MV-26098"]) in anchors
    assert ("2026-12-01", ["LV-26016"]) in anchors


def test_parse_rejects_unknown_product() -> None:
    rows = [
        ["2026年11月01日～2026年11月30日103发酵青霉素计划"],
        [None, "日期", 1.0, 2.0, 3.0],
        ["种子罐", None, "MV-26098", None],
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


async def test_generate_backfills_and_keeps_done() -> None:
    """真实库：锚点倒推三行任务 → 打勾 → 再生成勾选保留。"""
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
            # 3 个锚点共 4 个批次（复合拆分后）× 3 行任务 = 12
            assert result["created"] == 12
            assert result["anchors"] == 3

            tasks = await svc.list_tasks("美伐他汀")
            # 锚点 MV-26100：接种 11-03 → 传斜面 11-（3-4 天 = 10 月 30 日）→ 配 10-29
            cross = [t for t in tasks if t.batch_no == "MV-26100"]
            assert [(t.task_date.isoformat(), t.label) for t in cross] == [
                ("2026-10-29", "配培养基"),
                ("2026-10-30", "传斜面"),
                ("2026-11-03", "种子罐接种"),
            ]

            # 打勾 → 重新生成 → 勾选保留
            await svc.set_done(cross[0].id, True)
            again = await svc.generate_from_archive("美伐他汀")
            assert again["kept_done"] == 1
            tasks_after = await svc.list_tasks("美伐他汀")
            matched = [t for t in tasks_after if t.batch_no == "MV-26100"]
            assert [t.done for t in matched] == [True, False, False]
            assert len(tasks_after) == 12
            assert all(t.product_name == "美伐他汀" for t in tasks_after)

            # 清理
            await session.execute(delete(SeedCultureScheduleTask))
            await session.delete(archive)
            await session.commit()
    finally:
        await engine.dispose()


def test_supported_products_contains_mv() -> None:
    assert "美伐他汀" in SeedCultureScheduleService.supported_products()
