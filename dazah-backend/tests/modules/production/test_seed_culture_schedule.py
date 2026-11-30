"""菌种排产解析与服务 coverage。

解析：月历模板（配/传/种子罐/接种量行）→ 配/传任务，含复合编号拆分、
换行编号、多月块、未知品种报错、发酵侧旧模板无配传行。
服务：真实测试库上 generate（保留勾选）/ list / set_done 全链路。
"""

from datetime import date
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

# 用户提供的月历模板结构（美伐 103 发酵，截取 9 天）
NOVEMBER_MV_ROWS: list[list[Any]] = [
    ["2026年11月01日～2026年11月30日103发酵美伐计划"],
    [None, 1, 2, 3, 4, 5, 6, 7, 8, 9],
    [
        "配",
        "配105/106",
        None,
        "配107",
        None,
        "配007",
        None,
        "配108\n/109",
        None,
        "配110/111",
    ],
    [
        "传",
        "传006",
        "传105/106",
        None,
        "传107",
        None,
        "传007",
        None,
        "传108\n/109",
        None,
    ],
    ["种子罐", None, None, "MV-26098/099", None, None, "MV-26100", None, None],
    ["接种量", None, None, 440.0, None, None, 220.0, None, None],
]


def _task_tuples(
    parsed: dict[str, Any], month: int | None = None
) -> list[tuple[str, str, str]]:
    items: list[tuple[str, str, str]] = []
    for block in parsed["blocks"]:
        if month is not None and block["month"] != month:
            continue
        for task in block["tasks"]:
            items.append(
                (task["task_date"].isoformat(), task["task_type"], task["batch_no"])
            )
    return items


def test_parse_november_mv_template() -> None:
    parsed = parse_seed_culture_schedule(NOVEMBER_MV_ROWS)
    assert parsed["product_name"] == "美伐他汀"
    assert parsed["transfer_label"] == "传斜面"

    items = _task_tuples(parsed, month=11)
    # 配：复合编号拆两批、单编号一批、换行编号正常拆
    assert ("2026-11-01", "media", "105") in items
    assert ("2026-11-01", "media", "106") in items
    assert ("2026-11-03", "media", "107") in items
    assert ("2026-11-05", "media", "007") in items
    assert ("2026-11-07", "media", "108") in items
    assert ("2026-11-07", "media", "109") in items
    assert ("2026-11-09", "media", "110") in items
    # 传：与配独立成行
    assert ("2026-11-01", "transfer", "006") in items
    assert ("2026-11-02", "transfer", "105") in items
    assert ("2026-11-02", "transfer", "106") in items
    assert ("2026-11-04", "transfer", "107") in items
    assert ("2026-11-06", "transfer", "007") in items
    # 种子罐/接种量行不进任务
    assert not any("MV-" in b for _, _, b in items)
    assert len(items) == 15


def test_parse_multiple_month_blocks() -> None:
    rows: list[list[Any]] = [
        ["2026年11月01日～2026年11月30日103发酵美伐计划"],
        [None, 1, 2, 3],
        ["配", "配105", None, None],
        ["传", "传006", None, None],
        ["2026年12月01日～2026年12月31日103发酵美伐计划"],
        [None, 1, 2, 3],
        ["配", None, "配121", None],
        ["传", None, "传110", None],
    ]
    parsed = parse_seed_culture_schedule(rows)
    assert parsed["product_name"] == "美伐他汀"
    assert [b["month"] for b in parsed["blocks"]] == [11, 12]
    assert ("2026-11-01", "media", "105") in _task_tuples(parsed, month=11)
    assert ("2026-12-02", "media", "121") in _task_tuples(parsed, month=12)


def test_parse_rejects_unknown_product() -> None:
    rows = [
        ["2026年11月01日～2026年11月30日103发酵青霉素计划"],
        [None, 1, 2],
        ["配", "配001", None],
    ]
    with pytest.raises(SeedScheduleParseError):
        parse_seed_culture_schedule(rows)


def test_parse_fermentation_side_template_has_no_tasks() -> None:
    # 旧版发酵侧模板：无配/传行 → 块存在但任务为空
    rows = [
        ["2026年11月01日～2026年11月30日103发酵美伐计划"],
        [None, 1, 2, 3],
        ["种子罐", None, None, "MV-26009/010"],
        ["接种量", None, None, 400.0],
    ]
    parsed = parse_seed_culture_schedule(rows)
    assert parsed["blocks"][0]["tasks"] == []


async def test_generate_list_and_done_roundtrip() -> None:
    """真实库：生成（勾选保留）→ 清单 → 打勾 → 再生成勾选仍在。"""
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
                col_count=9,
            )
            session.add(archive)
            await session.commit()

            svc = SeedCultureScheduleService(session)
            result = await svc.generate_from_archive("美伐他汀")
            assert result["created"] == 15
            assert result["archive_id"] == str(archive.id)

            tasks = await svc.list_tasks("美伐他汀")
            assert len(tasks) == 15
            first_media = next(
                t
                for t in tasks
                if t.task_date == date(2026, 11, 1) and t.task_type == "media"
            )
            assert first_media.batch_no == "105"
            assert first_media.label == "配培养基"
            first_transfer = next(
                t
                for t in tasks
                if t.task_date == date(2026, 11, 1) and t.task_type == "transfer"
            )
            assert first_transfer.label == "传斜面"

            # 打勾 → 重新生成 → 勾选保留
            await svc.set_done(first_media.id, True)
            again = await svc.generate_from_archive("美伐他汀")
            assert again["kept_done"] == 1
            tasks_after = await svc.list_tasks("美伐他汀")
            matched = [
                t
                for t in tasks_after
                if t.task_date == date(2026, 11, 1)
                and t.task_type == "media"
                and t.batch_no == "105"
            ]
            assert [t.done for t in matched] == [True]

            # 未勾选任务在重新生成后被清掉重排（无残留重复）
            assert len(tasks_after) == 15

            # 清理
            await session.execute(delete(SeedCultureScheduleTask))
            await session.delete(archive)
            await session.commit()
    finally:
        await engine.dispose()


def test_supported_products_contains_mv() -> None:
    assert "美伐他汀" in SeedCultureScheduleService.supported_products()
