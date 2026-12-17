"""按日期汇总的判定规则（纯逻辑，不连库）：

- 异常登记能否解释一处排产变动（批号 / 阶段 / 日期 / 罐号怎么算对上）；
- 先减后又加回视为已恢复，不再提示补录；
- 一天的状态判定与导出内容。
"""

from __future__ import annotations

import io
from datetime import UTC, date, datetime
from typing import Any
from uuid import uuid4

import openpyxl

from app.modules.production import schedule_change_service
from app.modules.production import schedule_daily_service as service
from app.modules.production.fermentation_batch_actual_models import (
    FermentationBatchActual,
)
from app.modules.production.schedule_anomaly_models import ScheduleAnomalyRecord
from app.modules.production.schedule_anomaly_service import AnomalyRow
from app.modules.production.schedule_change_models import ScheduleChangeEvent
from app.modules.production.schedule_change_service import (
    ADDED,
    MOVED,
    REMOVED,
    ChangeRow,
    PlanChange,
)
from app.modules.production.schedule_planned_events import (
    DUMP,
    FERMENT,
    SEED_SECONDARY,
    PlannedEvent,
)


def _anomaly(
    *,
    event_date: date,
    batch_no: str | None = None,
    tank_no: str | None = None,
    stage: str | None = None,
    reason: str = "测试原因",
) -> ScheduleAnomalyRecord:
    return ScheduleAnomalyRecord(
        id=uuid4(),
        product_code="FA",
        batch_no=batch_no,
        tank_no=tank_no,
        stage=stage,
        anomaly_type="reduced",
        event_date=event_date,
        reason=reason,
    )


def _change(
    kind: str = REMOVED,
    *,
    stage: str = FERMENT,
    batch_no: str = "FA26314",
    event_date: date = date(2026, 12, 5),
    tank_no: str | None = "303A",
    new_tank_no: str | None = None,
) -> PlanChange:
    return PlanChange(kind, stage, batch_no, event_date, tank_no, new_tank_no)


def test_batch_anomaly_explains_same_batch_within_window() -> None:
    change = _change()
    # 登记日与变动日相差 7 天内、阶段一致 → 对上
    assert service.anomaly_explains(
        _anomaly(event_date=date(2026, 12, 5), batch_no="FA26314", stage="ferment"),
        change,
    )
    assert service.anomaly_explains(
        _anomaly(event_date=date(2026, 11, 29), batch_no="FA26314"), change
    )
    # 超出 7 天 → 对不上
    assert not service.anomaly_explains(
        _anomaly(event_date=date(2026, 11, 27), batch_no="FA26314"), change
    )
    # 阶段不一致 → 对不上
    assert not service.anomaly_explains(
        _anomaly(event_date=date(2026, 12, 5), batch_no="FA26314", stage="seed"), change
    )


def test_batch_anomaly_accepts_number_only_and_composite_batches() -> None:
    """登记时只写编号、或写复合批号，都能对上拆分后的批号。"""
    change = _change(stage=FERMENT, batch_no="MV-26010")
    assert service.anomaly_explains(
        _anomaly(event_date=date(2026, 12, 5), batch_no="MV-26009/010"), change
    )
    assert service.anomaly_explains(
        _anomaly(event_date=date(2026, 12, 5), batch_no="26010"), change
    )
    # 太短的编号不算匹配，避免 14 对上所有尾号 14 的批
    assert not service.anomaly_explains(
        _anomaly(event_date=date(2026, 12, 5), batch_no="10"), change
    )
    assert not service.anomaly_explains(
        _anomaly(event_date=date(2026, 12, 5), batch_no="MV-26011"), change
    )


def test_seed_anomaly_covers_secondary_seed_stage() -> None:
    """三级发酵：登记阶段为「种子」的异常同时解释一级、二级种子的变动。"""
    seed2_change = _change(stage=SEED_SECONDARY, batch_no="MC-26001")
    assert service.anomaly_explains(
        _anomaly(event_date=date(2026, 12, 5), batch_no="MC-26001", stage="seed"),
        seed2_change,
    )
    assert not service.anomaly_explains(
        _anomaly(event_date=date(2026, 12, 5), batch_no="MC-26001", stage="ferment"),
        seed2_change,
    )


def test_date_only_anomaly_explains_every_change_that_day() -> None:
    same_day = date(2026, 12, 5)
    date_only = _anomaly(event_date=same_day)
    assert service.anomaly_explains(date_only, _change())
    assert service.anomaly_explains(
        date_only, _change(stage=DUMP, batch_no="FA26300", tank_no="304A")
    )
    # 别的天的变动解释不了
    assert not service.anomaly_explains(
        date_only, _change(event_date=date(2026, 12, 6))
    )


def test_date_only_anomaly_with_tank_requires_same_tank() -> None:
    same_day = date(2026, 12, 5)
    assert service.anomaly_explains(
        _anomaly(event_date=same_day, tank_no="303A"), _change(tank_no="303A")
    )
    assert not service.anomaly_explains(
        _anomaly(event_date=same_day, tank_no="304A"), _change(tank_no="303A")
    )
    # 换罐的调整：原罐号或新罐号对得上即可
    moved = _change(MOVED, tank_no="303A", new_tank_no="304A")
    assert service.anomaly_explains(
        _anomaly(event_date=same_day, tank_no="304A"), moved
    )


def _change_rows(*specs: tuple[str, date, str]) -> list[ChangeRow]:
    rows: list[ChangeRow] = []
    for kind, event_date, batch_no in specs:
        event = ScheduleChangeEvent(
            id=uuid4(),
            product_code="FA",
            event_date=event_date,
            stage=FERMENT,
            batch_no=batch_no,
            change_kind=kind,
        )
        rows.append(ChangeRow(event, datetime.now(UTC), None))
    return rows


def test_removed_then_added_back_is_restored() -> None:
    day = date(2026, 12, 5)
    rows = _change_rows((REMOVED, day, "FA26314"), (ADDED, day, "FA26314"))
    assert service.find_restored(rows) == {0, 1}

    reversed_order = _change_rows((ADDED, day, "FA26314"), (REMOVED, day, "FA26314"))
    assert service.find_restored(reversed_order) == {0, 1}


def test_unpaired_or_different_changes_are_not_restored() -> None:
    day = date(2026, 12, 5)
    only_removed = _change_rows((REMOVED, day, "FA26314"))
    assert service.find_restored(only_removed) == set()

    # 减的是 12-05、加回在 12-06：不是原样恢复
    moved_days = _change_rows(
        (REMOVED, day, "FA26314"), (ADDED, date(2026, 12, 6), "FA26314")
    )
    assert service.find_restored(moved_days) == set()

    # 不同批号互不抵消
    other_batch = _change_rows((REMOVED, day, "FA26314"), (ADDED, day, "FA26315"))
    assert service.find_restored(other_batch) == set()

    # 调整不参与抵消
    adjusted = _change_rows((MOVED, day, "FA26314"), (ADDED, day, "FA26314"))
    assert service.find_restored(adjusted) == set()


# 以下用例的"今天"：安排日 12-05 已经过去
TODAY = date(2026, 12, 7)


def _planned_event(stage: str, batch_no: str, hour: int = 21) -> PlannedEvent:
    from datetime import time

    return PlannedEvent(stage, batch_no, "303A", date(2026, 12, 5), time(hour, 0))


def _change_payload(kind: str, *, explained: bool, restored: bool = False) -> dict:
    return {
        "id": str(uuid4()),
        "event_date": "2026-12-05",
        "stage": FERMENT,
        "stage_label": "发酵",
        "batch_no": "FA26314",
        "tank_no": "303A",
        "change_kind": kind,
        # 说法与变动记录同源（减批 / 加批 / 调整）
        "change_label": schedule_change_service.change_label(kind, FERMENT),
        "old_at": "2026-12-05T21:00:00",
        "new_at": None,
        "explained": explained,
        "restored": restored,
    }


def test_day_status_pending_explained_registered_normal_blank() -> None:
    day = date(2026, 12, 5)
    event = _planned_event(FERMENT, "FA26314")
    anomaly = AnomalyRow(
        _anomaly(event_date=day, batch_no="FA26314", reason="罐体检查"), "张三", None
    )

    blank = service.build_day(
        day,
        events=[],
        changes=[],
        anomalies=[],
        actuals={},
        moved_in={},
        today=TODAY,
    )
    assert (blank["status"], blank["status_label"]) == (service.STATUS_BLANK, "无安排")

    normal = service.build_day(
        day,
        events=[event],
        changes=[],
        anomalies=[],
        actuals={},
        moved_in={},
        today=TODAY,
    )
    assert normal["status"] == service.STATUS_NORMAL

    registered = service.build_day(
        day,
        events=[event],
        changes=[],
        anomalies=[anomaly],
        actuals={},
        moved_in={},
        today=TODAY,
    )
    assert registered["status"] == service.STATUS_REGISTERED
    assert registered["anomalies"][0]["reason"] == "罐体检查"
    assert registered["anomalies"][0]["created_by_name"] == "张三"

    pending = service.build_day(
        day,
        events=[event],
        changes=[_change_payload(MOVED, explained=False)],
        anomalies=[anomaly],
        actuals={},
        moved_in={},
        today=TODAY,
    )
    assert pending["status"] == service.STATUS_PENDING

    explained = service.build_day(
        day,
        events=[event],
        changes=[_change_payload(MOVED, explained=True)],
        anomalies=[anomaly],
        actuals={},
        moved_in={},
        today=TODAY,
    )
    assert explained["status"] == service.STATUS_EXPLAINED

    # 先减后加回：变动还在，但不再提示补录
    restored = service.build_day(
        day,
        events=[event],
        changes=[
            _change_payload(REMOVED, explained=False, restored=True),
            _change_payload(ADDED, explained=False, restored=True),
        ],
        anomalies=[],
        actuals={},
        moved_in={},
        today=TODAY,
    )
    assert restored["status"] == service.STATUS_EXPLAINED


def test_day_events_carry_change_markers_and_removed_plan() -> None:
    day = date(2026, 12, 5)
    kept = _planned_event(FERMENT, "FA26314")
    added = _planned_event(FERMENT, "FA26320", hour=22)
    removed_change = _change_payload(REMOVED, explained=False)
    removed_change.update(
        batch_no="FA26309", tank_no="302A", old_at="2026-12-05T20:00:00"
    )
    changes = [_change_payload(ADDED, explained=False), removed_change]
    changes[0].update(batch_no="FA26320", tank_no="302A")

    result = service.build_day(
        day,
        events=[added, kept],
        changes=changes,
        anomalies=[],
        actuals={},
        moved_in={(FERMENT, "FA26320", day): datetime(2026, 12, 3, 21, 0)},
        today=TODAY,
    )

    assert [
        (e["batch_no"], e["planned_time"], e["change_kind"]) for e in result["events"]
    ] == [
        ("FA26309", "20:00", "removed"),  # 已取消的安排补回当天
        ("FA26314", "21:00", None),
        ("FA26320", "22:00", "added"),
    ]
    added_event = result["events"][2]
    assert added_event["moved_from"] == "12-03 21:00"
    assert added_event["change_label"] == "加批"
    assert result["events"][0]["change_label"] == "减批"
    assert result["status"] == service.STATUS_PENDING


def test_day_marks_missing_actual_only_for_past_current_ferment() -> None:
    """方案：实际数据不全时"实际"标成未录入，不去猜。

    只标"进发酵罐、安排日已过、当前仍在排产里"的批次；没到时间的、已取消的不标。
    """
    day = date(2026, 12, 5)
    kept = _planned_event(FERMENT, "FA26314")
    recorded = _planned_event(FERMENT, "FA26315")
    seed = _planned_event("seed", "FA26316")
    removed = _change_payload(REMOVED, explained=False)
    removed.update(batch_no="FA26309", tank_no="302A")
    actuals = {
        "FA26315": FermentationBatchActual(
            product_code="FA",
            batch_no="FA26315",
            inoculated_at=datetime(2026, 12, 5, 21, 30),
        )
    }
    arguments: dict[str, Any] = {
        "events": [kept, recorded, seed],
        "changes": [removed],
        "anomalies": [],
        "actuals": actuals,
        "moved_in": {},
    }

    result = service.build_day(day, today=TODAY, **arguments)

    assert {e["batch_no"]: e["actual_missing"] for e in result["events"]} == {
        "FA26309": False,  # 已取消的安排：本来就不会有实际记录
        "FA26314": True,
        "FA26315": False,  # 按批号对上了实际记录
        "FA26316": False,  # 种子罐没有实际来源，不标
    }
    assert result["events"][2]["actual_inoculated_at"] == "2026-12-05T21:30:00"

    # 当天和之后的安排还没到时间，不算未录入
    for today in (day, date(2026, 12, 4)):
        later = service.build_day(day, today=today, **arguments)
        assert not any(e["actual_missing"] for e in later["events"])

    # 导出里同样标出来；已取消的安排不占"实际"列，已录入的写出实际时刻
    sheet = openpyxl.load_workbook(
        io.BytesIO(service.build_daily_workbook([result]))
    ).active
    assert sheet is not None
    row = [cell.value for cell in next(sheet.iter_rows(min_row=2, max_row=2))]
    assert (
        row[3] == "发酵 FA26314（303A）：未录入\n发酵 FA26315（303A）：进罐 12-05 21:30"
    )


def test_daily_workbook_lists_plan_changes_and_anomalies() -> None:
    day = date(2026, 12, 5)
    anomaly = AnomalyRow(
        _anomaly(event_date=day, batch_no="FA26314", reason="罐体检查"), "张三", None
    )
    payload = service.build_day(
        day,
        events=[_planned_event(FERMENT, "FA26314")],
        changes=[_change_payload(MOVED, explained=True)],
        anomalies=[anomaly],
        actuals={},
        moved_in={},
        today=TODAY,
    )
    payload["changes"][0]["new_at"] = "2026-12-06T22:30:00"

    content = service.build_daily_workbook([payload])

    sheet = openpyxl.load_workbook(io.BytesIO(content)).active
    assert sheet is not None
    header = [cell.value for cell in next(sheet.iter_rows(min_row=1, max_row=1))]
    assert header == [
        "日期",
        "状态",
        "排产安排",
        "实际进罐",
        "排产变动",
        "异常登记",
        "实际放罐及产量",
        "进罐待补录",
    ]
    row = [cell.value for cell in next(sheet.iter_rows(min_row=2, max_row=2))]
    assert row[0] == "2026-12-05"
    assert row[1] == "已说明"
    assert row[2] == "发酵 FA26314（303A） 21:00"
    # 安排日已过却没有实际记录：明确标成未录入
    assert row[3] == "发酵 FA26314（303A）：未录入"
    assert row[4] == "调整 发酵 FA26314（303A）：12-05 21:00 → 12-06 22:30（已说明）"
    assert "罐体检查" in row[5] and "张三" in row[5]
