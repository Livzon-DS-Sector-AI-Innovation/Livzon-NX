"""排产安排解析：各产品排产表 → 统一的安排事件（阶段 / 批号 / 罐号 / 日期 / 时刻）。"""

from __future__ import annotations

import logging
from datetime import date, time

import pytest

from app.modules.production import schedule_planned_events as plan
from tests.unit.test_fermentation_board_service import (
    _dr_rows,
    _mini_rows,
    _statin_rows,
)


def _event(
    stage: str,
    batch_no: str,
    tank_no: str,
    day: date,
    hour: int | None = None,
    minute: int = 0,
) -> plan.PlannedEvent:
    planned_time = time(hour, minute) if hour is not None else None
    return plan.PlannedEvent(stage, batch_no, tank_no, day, planned_time)


def _mc_rows() -> list[list]:
    """MC 放罐计划块（行布局与真实表一致）：一级种子 → 二级种子 → 发酵。"""
    blank = [""] * 4
    return [
        ["2026年01月MC放罐计划"],
        ["序号", 1, 2, 3],
        ["一级种子罐", "MC-26001", "MC-26002", ""],
        ["", "A102", "A101", ""],
        ["", "16:00:00", "16:00:00", ""],
        ["二级种子罐", "", "MC-26001", "MC-26002"],
        ["", "", "A203", "A204"],
        ["", "", "15:00:00", "15:00:00"],
        ["发酵罐", "", "", "MC-26001/002"],
        ["", "", "", "A301"],
        ["", "", "", "14:00:00"],
        ["放罐", "", "", ""],
        blank,
        blank,
        blank,
        ["备注", "黄色正常罐批。"],
    ]


def _mv_rows_with_seed_tanks() -> list[list]:
    """美伐块（取真实表的行布局）：种子罐下一行是罐号，再下一行是接种时间。"""
    return [
        ["2026年3月01日～2026年3月31日103发酵美伐计划"],
        ["", "日期", 1.0, 2.0, 3.0],
        ["时间", "罐号"],
        ["种子罐", "", "MV-26009/010", ""],
        ["", "", "402B", ""],
        ["接种时间", "", "11:00", ""],
        ["接种量", "", 400.0, ""],
        ["发酵罐", "", "", "MV-26009/010", ""],
        ["", "", "", "303B/305B", ""],
        ["移种", "", "", "16:00:00", ""],
        ["放罐", "", "", "", ""],
        ["放罐时间", "", "", "", ""],
    ]


def test_fa_plan_reads_one_seed_ferment_dump_per_day() -> None:
    result = plan.planned_events("FA", _mini_rows())

    # 按日期列依次输出，每天按种子 → 发酵 → 放罐的行顺序
    assert result.events == (
        _event(plan.SEED, "FA-S0", "202A", date(2026, 8, 27), 20),
        _event(plan.FERMENT, "FA-M0", "302A", date(2026, 8, 27), 21),
        _event(plan.DUMP, "FA-PREV", "302A", date(2026, 8, 27), 10),
        _event(plan.SEED, "FA-S1", "201A", date(2026, 8, 28), 20),
        _event(plan.FERMENT, "FA-M1", "303A", date(2026, 8, 28), 21),
        _event(plan.SEED, "FA-S2", "202A", date(2026, 8, 29), 20),
        _event(plan.FERMENT, "FA-M2", "304A", date(2026, 8, 29), 21),
        _event(plan.SEED, "FA-S3", "201A", date(2026, 8, 30), 20),
        _event(plan.FERMENT, "FA-M3", "302A", date(2026, 8, 30), 21),
        _event(plan.DUMP, "FA-M0", "302A", date(2026, 8, 30), 10),
    )
    # 排产表覆盖到的日期 = 写了日期的列
    assert result.covered_dates == frozenset(
        {date(2026, 8, 27), date(2026, 8, 28), date(2026, 8, 29), date(2026, 8, 30)}
    )


def test_dr_plan_splits_composite_batches_and_keeps_tankless_seeds() -> None:
    rows = _dr_rows()
    # 9 月块：种子行写复合批号 + 复合罐号；另一格只写批号不写罐号
    rows[15][3] = "DR-26035/36"
    rows[16][3] = "B306/302"
    rows[15][15] = "中试-2629"

    result = plan.planned_events("DR", rows)
    events = set(result.events)

    # 复合批号按位置拆分并配对罐号
    assert _event(plan.SEED, "DR-26035", "B306", date(2026, 9, 3)) in events
    assert _event(plan.SEED, "DR-26036", "B302", date(2026, 9, 3)) in events
    # 没写罐号的种子照样保留（罐号留空），不会被当成减批
    assert _event(plan.SEED, "中试-2629", "", date(2026, 9, 15)) in events
    # 进罐 / 放罐沿用看板规则：复合批号拆分配对，纯文字说明不算批次
    assert _event(plan.FERMENT, "DR-26035", "B401", date(2026, 9, 9)) in events
    assert _event(plan.FERMENT, "DR-26036", "B402", date(2026, 9, 9)) in events
    assert _event(plan.FERMENT, "DR-26035", "B402", date(2026, 9, 1)) in events
    assert _event(plan.DUMP, "DR-2617", "B401", date(2026, 9, 3)) in events
    assert not any(e.batch_no == "进两个种子" for e in result.events)
    # 8 月块遗留批次（8/20 进罐）也在安排里
    assert _event(plan.FERMENT, "DR-2617", "B401", date(2026, 8, 20)) in events
    assert date(2026, 8, 20) in result.covered_dates
    assert date(2026, 9, 25) in result.covered_dates


def test_mc_plan_reads_three_stage_chain_per_batch() -> None:
    result = plan.planned_events("MC", _mc_rows())

    assert result.events == (
        _event(plan.SEED, "MC-26001", "A102", date(2026, 1, 1), 16),
        _event(plan.SEED, "MC-26002", "A101", date(2026, 1, 2), 16),
        _event(plan.SEED_SECONDARY, "MC-26001", "A203", date(2026, 1, 2), 15),
        _event(plan.SEED_SECONDARY, "MC-26002", "A204", date(2026, 1, 3), 15),
        # 复合批号拆成两批；罐号只写一个时两批同罐
        _event(plan.FERMENT, "MC-26001", "A301", date(2026, 1, 3), 14),
        _event(plan.FERMENT, "MC-26002", "A301", date(2026, 1, 3), 14),
    )
    assert result.covered_dates == frozenset(
        {date(2026, 1, 1), date(2026, 1, 2), date(2026, 1, 3)}
    )


def test_mc_plan_pairs_composite_batches_with_two_fermenters() -> None:
    """复合批号写了复合罐号（26246/47 + A304/311）：按位置配对，各进各的罐。"""
    rows = _mc_rows()
    rows[9][3] = "A301/302"
    rows[11][3] = "MC-26001/002"
    # 样例里的空白行是同一个列表对象，放罐罐号、时刻两行各自换成独立列表
    rows[12] = ["", "", "", "A301/302"]
    rows[13] = ["", "", "", "08:00:00"]

    events = set(plan.planned_events("MC", rows).events)

    assert _event(plan.FERMENT, "MC-26001", "A301", date(2026, 1, 3), 14) in events
    assert _event(plan.FERMENT, "MC-26002", "A302", date(2026, 1, 3), 14) in events
    assert _event(plan.DUMP, "MC-26001", "A301", date(2026, 1, 3), 8) in events
    assert _event(plan.DUMP, "MC-26002", "A302", date(2026, 1, 3), 8) in events


def test_statin_plan_reads_pairs_turn_and_dump() -> None:
    result = plan.planned_events("MV", _statin_rows())
    events = set(result.events)

    # 两批一组：复合批号拆成两批，进罐时分别进 303B / 305B
    assert _event(plan.SEED, "MV-26069", "", date(2026, 6, 1)) in events
    assert _event(plan.SEED, "MV-26070", "", date(2026, 6, 1)) in events
    assert _event(plan.FERMENT, "MV-26069", "303B", date(2026, 6, 1), 16) in events
    assert _event(plan.FERMENT, "MV-26070", "305B", date(2026, 6, 1), 16) in events
    # 倒罐：两批并入 301A 继续；倒罐后从 301A 放罐
    assert _event(plan.TURN, "MV-26069", "301A", date(2026, 6, 6), 9) in events
    assert _event(plan.TURN, "MV-26070", "301A", date(2026, 6, 6), 9) in events
    assert _event(plan.DUMP, "MV-26069", "301A", date(2026, 6, 12), 16) in events
    assert _event(plan.DUMP, "MV-26070", "301A", date(2026, 6, 12), 16) in events
    lv_events = set(plan.planned_events("LV", _statin_rows()).events)
    assert events.isdisjoint(lv_events)
    assert _event(plan.TURN, "LV-26016", "301A", date(2026, 6, 13), 21) in lv_events
    # 直放批按罐格位置对应
    assert _event(plan.DUMP, "MV-26063", "304B", date(2026, 6, 3), 16) in events
    assert _event(plan.DUMP, "MV-26064", "306B", date(2026, 6, 3), 16) in events
    assert _event(plan.FERMENT, "LV-26016", "305B", date(2026, 6, 11), 19) in lv_events
    assert _event(plan.FERMENT, "LV-26017", "303B", date(2026, 7, 1), 16) in lv_events
    # 「待放302B」这类文字不是批号
    assert not any(e.batch_no.startswith("待放") for e in result.events)
    # 三个自然月块都被覆盖
    assert date(2026, 5, 31) in result.covered_dates
    assert date(2026, 6, 30) in result.covered_dates
    assert date(2026, 7, 31) in result.covered_dates


def test_statin_seed_tank_comes_from_unlabeled_row_below() -> None:
    result = plan.planned_events("MV", _mv_rows_with_seed_tanks())

    seeds = [e for e in result.events if e.stage == plan.SEED]
    assert sorted(seeds, key=lambda e: e.batch_no) == [
        plan.PlannedEvent(plan.SEED, "MV-26009", "402B", date(2026, 3, 1), time(11, 0)),
        plan.PlannedEvent(plan.SEED, "MV-26010", "402B", date(2026, 3, 1), time(11, 0)),
    ]
    # 紧跟在种子罐行下面的「接种时间」是带标签的行，不能当成罐号行
    assert all(e.tank_no != "11:00" for e in result.events)
    # 发酵罐行的时刻在「移种」行
    assert _event(plan.FERMENT, "MV-26009", "303B", date(2026, 3, 2), 16) in set(
        result.events
    )


def test_statin_seed_time_read_when_no_tank_row() -> None:
    """样例里没有罐号行时罐号留空，接种时间仍然读得到。"""
    result = plan.planned_events("LV", _statin_rows())
    july_seed = [
        e for e in result.events if e.stage == plan.SEED and e.batch_no == "LV-26017"
    ]
    assert july_seed == [
        plan.PlannedEvent(plan.SEED, "LV-26017", "", date(2026, 7, 1), time(11, 0))
    ]


def test_unsupported_product_and_empty_rows_return_no_plan() -> None:
    assert plan.planned_events("LN", _mini_rows()) == plan.EMPTY_PLAN
    assert plan.planned_events("FA", []) == plan.EMPTY_PLAN


def test_malformed_block_is_skipped_and_others_still_parsed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """一个周期块坏了只跳过它（记告警），不影响其余块的安排。"""
    good = _mini_rows()
    # 坏块：只有标题行，后面的日期行不存在
    broken_title = ["2026年07月27日～2026年08月26日103车间FA450T罐排产"]
    with caplog.at_level(
        logging.WARNING, logger="app.modules.production.schedule_planned_events"
    ):
        result = plan.planned_events("FA", [*good, broken_title])

    assert len(result.events) == 10
    assert date(2026, 7, 27) not in result.covered_dates
    assert date(2026, 8, 27) in result.covered_dates
    assert "排产安排解析失败" in caplog.text
    assert "第 17 行周期块" in caplog.text


def test_group_by_batch_keeps_earliest_occurrence() -> None:
    early = _event(plan.FERMENT, "DR-26035", "B401", date(2026, 9, 9))
    late = _event(plan.FERMENT, "DR-26035", "B402", date(2026, 9, 12))
    other = _event(plan.SEED, "DR-26035", "B202", date(2026, 9, 8))

    grouped = plan.group_by_batch([late, early, other])

    assert grouped == {
        (plan.FERMENT, "DR-26035"): early,
        (plan.SEED, "DR-26035"): other,
    }
