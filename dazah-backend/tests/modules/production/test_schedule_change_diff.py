"""新旧排产比对：换表时判定减批 / 调整 / 加批，整块换月不算变动。"""

from __future__ import annotations

from datetime import date, time

from app.modules.production import schedule_change_service as service
from app.modules.production.schedule_planned_events import (
    DUMP,
    FERMENT,
    SEED,
    PlannedEvent,
    ProductPlan,
)
from tests.unit.test_fermentation_board_service import _mini_rows


def _ev(
    stage: str,
    batch_no: str,
    day: date,
    tank: str = "303A",
    hour: int = 21,
    minute: int = 0,
) -> PlannedEvent:
    return PlannedEvent(stage, batch_no, tank, day, time(hour, minute))


def _plan(events: list[PlannedEvent], covered: list[date]) -> ProductPlan:
    return ProductPlan(tuple(events), frozenset(covered))


_DECEMBER = [date(2026, 12, day) for day in range(1, 27)]


def test_removed_batch_becomes_reduced_change() -> None:
    """旧版排了、新版没了：记一条减批，带上原安排的日期、罐号和时刻。"""
    removed = _ev(SEED, "FA26314", date(2026, 12, 5))
    old = _plan([removed, _ev(SEED, "FA26315", date(2026, 12, 6))], _DECEMBER)
    new = _plan([_ev(SEED, "FA26315", date(2026, 12, 6))], _DECEMBER)

    changes = service.diff_plans(old, new)

    assert changes == [
        service.PlanChange(
            service.REMOVED,
            SEED,
            "FA26314",
            date(2026, 12, 5),
            "303A",
            None,
            removed.at,
            None,
        )
    ]
    assert changes[0].label == "减批"
    assert changes[0].stage_label == "种子"


def test_moved_batch_records_old_and_new_time_on_old_date() -> None:
    """挪了日期：变动记在原安排那一天（那天少了一罐），同时留下新日期。"""
    before = _ev(FERMENT, "FA26314", date(2026, 12, 5), hour=21)
    after = _ev(FERMENT, "FA26314", date(2026, 12, 8), hour=22, minute=30)
    old = _plan([before], _DECEMBER)
    new = _plan([after], _DECEMBER)

    changes = service.diff_plans(old, new)

    assert changes == [
        service.PlanChange(
            service.MOVED,
            FERMENT,
            "FA26314",
            date(2026, 12, 5),
            "303A",
            "303A",
            before.at,
            after.at,
        )
    ]
    assert changes[0].label == "调整"


def test_same_day_time_or_tank_change_is_also_adjusted() -> None:
    old = _plan(
        [_ev(FERMENT, "FA26314", date(2026, 12, 5), tank="303A", hour=21)], _DECEMBER
    )
    later = _plan(
        [_ev(FERMENT, "FA26314", date(2026, 12, 5), tank="303A", hour=23)], _DECEMBER
    )
    other_tank = _plan(
        [_ev(FERMENT, "FA26314", date(2026, 12, 5), tank="304A", hour=21)], _DECEMBER
    )

    (time_change,) = service.diff_plans(old, later)
    assert time_change.kind == service.MOVED
    assert time_change.old_at is not None and time_change.old_at.hour == 21
    assert time_change.new_at is not None and time_change.new_at.hour == 23

    (tank_change,) = service.diff_plans(old, other_tank)
    assert tank_change.kind == service.MOVED
    assert tank_change.tank_no == "303A" and tank_change.new_tank_no == "304A"
    assert tank_change.new_at == tank_change.old_at


def test_added_batch_on_covered_date_is_reported() -> None:
    added = _ev(FERMENT, "FA26320", date(2026, 12, 9), tank="302A", hour=22)
    old = _plan([_ev(SEED, "FA26314", date(2026, 12, 5))], _DECEMBER)
    new = _plan([_ev(SEED, "FA26314", date(2026, 12, 5)), added], _DECEMBER)

    changes = service.diff_plans(old, new)

    assert changes == [
        service.PlanChange(
            service.ADDED,
            FERMENT,
            "FA26320",
            date(2026, 12, 9),
            "302A",
            None,
            None,
            added.at,
        )
    ]
    assert changes[0].label == "加批"


def test_new_month_appended_is_not_a_change() -> None:
    """新表补了下个月的排产：旧表没覆盖那些日期，属于正常滚动，不算加批。"""
    november = [date(2026, 11, day) for day in range(1, 31)]
    old = _plan([_ev(SEED, "FA26301", date(2026, 11, 20))], november)
    new = _plan(
        [
            _ev(SEED, "FA26301", date(2026, 11, 20)),
            _ev(SEED, "FA26340", date(2026, 12, 3)),
        ],
        [*november, *_DECEMBER],
    )

    assert service.diff_plans(old, new) == []


def test_dropped_month_block_is_not_a_change() -> None:
    """新表不再带上上个月的块：那些日期不再覆盖，不能当成整月减批。"""
    old = _plan(
        [_ev(DUMP, "FA26290", date(2026, 11, 20))], [*_DECEMBER, date(2026, 11, 20)]
    )
    new = _plan([], _DECEMBER)

    assert service.diff_plans(old, new) == []


def test_identical_plans_produce_no_change() -> None:
    events = [
        _ev(SEED, "FA26314", date(2026, 12, 5), tank="202A", hour=20),
        _ev(FERMENT, "FA26315", date(2026, 12, 6)),
    ]
    old = _plan(events, _DECEMBER)
    new = _plan(list(events), _DECEMBER)

    assert service.diff_plans(old, new) == []


def test_same_batch_in_two_blocks_is_not_reported_twice() -> None:
    """同一批号跨块重复出现（周期头尾）时只取最早的一次，不误报减批。"""
    first = _ev(DUMP, "FA26290", date(2026, 11, 30), tank="304A", hour=10)
    again = _ev(DUMP, "FA26290", date(2026, 12, 1), tank="304A", hour=10)
    old = _plan([first, again], _DECEMBER)
    new = _plan([first], _DECEMBER)

    assert service.diff_plans(old, new) == []


def test_stages_are_compared_separately_for_same_batch() -> None:
    """同一批号种子取消、发酵还在：只记种子一条。"""
    seed = _ev(SEED, "MC-26001", date(2026, 12, 1), tank="A102", hour=16)
    ferment = _ev(FERMENT, "MC-26001", date(2026, 12, 3), tank="A301", hour=14)
    old = _plan([seed, ferment], _DECEMBER)
    new = _plan([ferment], _DECEMBER)

    changes = service.diff_plans(old, new)

    assert [(c.kind, c.stage, c.batch_no) for c in changes] == [
        (service.REMOVED, SEED, "MC-26001")
    ]


def test_changes_are_sorted_by_date_stage_and_batch() -> None:
    old = _plan([], _DECEMBER)
    new = _plan(
        [
            _ev(SEED, "FA26316", date(2026, 12, 5), tank="202A", hour=20),
            _ev(FERMENT, "FA26310", date(2026, 12, 4), hour=21),
            _ev(FERMENT, "FA26309", date(2026, 12, 4), hour=22),
        ],
        _DECEMBER,
    )

    changes = service.diff_plans(old, new)

    assert [(c.event_date, c.stage, c.batch_no) for c in changes] == [
        (date(2026, 12, 4), FERMENT, "FA26309"),
        (date(2026, 12, 4), FERMENT, "FA26310"),
        (date(2026, 12, 5), SEED, "FA26316"),
    ]


def test_change_labels_depend_on_kind_and_stage() -> None:
    assert service.change_label(service.REMOVED, SEED) == "减批"
    assert service.change_label(service.ADDED, FERMENT) == "加批"
    assert service.change_label(service.REMOVED, DUMP) == "取消放罐"
    assert service.change_label(service.ADDED, DUMP) == "新增放罐"
    assert service.change_label(service.REMOVED, service.TURN) == "取消倒罐"
    assert service.change_label(service.ADDED, service.TURN) == "新增倒罐"
    assert service.change_label(service.MOVED, DUMP) == "调整"


def test_diff_archive_rows_uses_real_sheet_layout() -> None:
    """端到端：两份 FA 排产行，新版取消 8/28 的种子、把 8/29 的进罐推迟一小时、
    取消 8/30 的放罐。"""
    old_rows = _mini_rows()
    new_rows = [list(row) for row in old_rows]
    new_rows[3][3] = ""  # 种子罐行第 3 列 = 8/28 的种子
    new_rows[8][4] = "22:00"  # 移种时间行第 4 列 = 8/29 的进罐时刻
    new_rows[9][5] = ""  # 放罐行第 5 列 = 8/30 的放罐（罐号、时刻还留着）

    changes = service.diff_archive_rows(
        product_code="FA", old_rows=old_rows, new_rows=new_rows
    )

    assert [(c.kind, c.stage, c.batch_no, c.event_date) for c in changes] == [
        (service.REMOVED, SEED, "FA-S1", date(2026, 8, 28)),
        (service.MOVED, FERMENT, "FA-M2", date(2026, 8, 29)),
        (service.REMOVED, DUMP, "FA-M0", date(2026, 8, 30)),
    ]
    moved = changes[1]
    assert moved.old_at is not None and moved.old_at.hour == 21
    assert moved.new_at is not None and moved.new_at.hour == 22
