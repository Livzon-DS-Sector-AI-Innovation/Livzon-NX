from datetime import date, datetime
from io import BytesIO

import pytest
from openpyxl import load_workbook

from app.modules.production.fermentation_batch_actual_models import (
    FermentationBatchActual,
)
from app.modules.production.schedule_daily_service import (
    build_batch_workbook,
    build_daily_workbook,
)
from app.modules.production.schedule_planned_events import PlannedEvent
from app.modules.production.schedule_tracking import build_tracking, filter_tracking


def test_compound_actual_shows_one_total_and_keeps_each_planned_tank() -> None:
    today = date(2026, 12, 8)
    number = "MV-26087/088"
    events = [
        PlannedEvent("ferment", "MV-26087", "303B", date(2026, 12, 1)),
        PlannedEvent("ferment", "MV-26088", "305B", date(2026, 12, 1)),
    ]
    actual = FermentationBatchActual(
        product_code="MV",
        batch_no=number,
        dumped_at=datetime(2026, 12, 8, 10),
        yield_kg=0,
    )
    day = dict(
        date=today.isoformat(),
        events=[],
        changes=[],
        anomalies=[],
        status="blank",
        status_label="无安排",
    )
    rows = build_tracking(
        [day], events, {number: actual}, date_from=today, date_to=today
    )
    assert len(rows) == 1
    row = rows[0]
    assert row["members"] == ["MV-26087", "MV-26088"]
    assert [e["tank_no"] for e in row["events"]] == ["303B", "305B"]
    assert day["actuals"] == [
        dict(batch_no=number, stage="dump", at="2026-12-08T10:00:00", yield_kg=0)
    ]
    assert day["status"] == "normal"
    summary = dict(
        batches=rows, days=[day], date_from=today.isoformat(), date_to=today.isoformat()
    )
    filter_tracking(
        summary, [], batch_no="MV-26088", only_pending=False, hide_blank=True
    )
    assert len(summary["days"]) == len(summary["batches"]) == 1
    sheet = load_workbook(BytesIO(build_batch_workbook(rows, has_turn=True))).active
    assert sheet is not None
    assert sheet["A2"].value == number and sheet["H2"].value == 0
    assert sheet["D1"].value == "倒罐"
    daily = load_workbook(BytesIO(build_daily_workbook(summary["days"]))).active
    assert daily is not None and "0 kg" in daily["G2"].value

    filter_tracking(
        summary, [], batch_no="", tank_no="303B", only_pending=False, hide_blank=False
    )
    assert summary["batches"][0]["batch_no"] == number
    assert summary["batches"][0]["yield_kg"] == 0
    assert [e["batch_no"] for e in summary["batches"][0]["events"]] == ["MV-26087"]
    assert summary["days"][0]["actuals"][0]["batch_no"] == number


def test_only_pending_includes_missing_and_keeps_unassigned_anomalies_on_the_day() -> (
    None
):
    today = date(2026, 12, 8)
    number = "FA26314"
    day = dict(
        date=today.isoformat(),
        events=[],
        changes=[],
        anomalies=[dict(batch_no=None, reason="车间停机")],
        status="registered",
        status_label="已登记",
    )
    rows = build_tracking(
        [day],
        [PlannedEvent("ferment", number, "303A", today)],
        {},
        date_from=today,
        date_to=today,
    )
    assert rows[0]["anomalies"] == []
    summary = dict(
        batches=rows, days=[day], date_from=today.isoformat(), date_to=today.isoformat()
    )
    missing = dict(
        event_date=today.isoformat(), batch_no=number, tank_no="303A", planned_time=None
    )
    filter_tracking(summary, [missing], batch_no="", only_pending=True, hide_blank=True)
    assert summary["days"][0]["missing"] == [missing]
    assert summary["batches"][0]["missing"] == [missing]
    assert summary["days"][0]["anomalies"][0]["batch_no"] is None


@pytest.mark.parametrize(
    ("tank", "batch", "expected"),
    [
        (" s201 ", "", ["26246", "26247"]),
        ("a304", "", ["26246"]),
        ("A30", "", []),
        ("S201", "247", ["26247"]),
        ("A304", "247", []),
    ],
)
def test_tank_filters_full_batches(tank: str, batch: str, expected: list[str]) -> None:
    day = date(2026, 9, 1)
    events = [
        PlannedEvent(stage, number, vessel, day)
        for number, ferment in [("26246", "A304"), ("26247", "A311")]
        for stage, vessel in [("seed", "S201"), ("ferment", ferment)]
    ]
    today = dict(
        date=day.isoformat(), events=[], changes=[], anomalies=[], status="normal"
    )
    rows = build_tracking([today], events, {}, date_from=day, date_to=day)
    summary = dict(
        batches=rows, days=[today], date_from=day.isoformat(), date_to=day.isoformat()
    )
    filter_tracking(
        summary, [], batch_no=batch, tank_no=tank, only_pending=False, hide_blank=False
    )
    assert [r["batch_no"] for r in summary["batches"]] == expected
    assert all(len(r["events"]) == 2 for r in summary["batches"])


@pytest.mark.parametrize(
    ("seed", "ferment", "expected"),
    [
        ("s201", "", ["MV-26087"]),
        ("", "305B", ["MV-26088"]),
        ("S201", "303B", ["MV-26087"]),
        ("S201", "305B", []),
        ("303B", "", []),
        ("", "S201", []),
    ],
)
def test_stage_filters_match_the_same_member(
    seed: str, ferment: str, expected: list[str]
) -> None:
    day = date(2026, 9, 1)
    number = "MV-26087/088"
    events = [
        PlannedEvent(stage, member, vessel, day)
        for member, seed_no, ferment_no in [
            ("MV-26087", "S201", "303B"),
            ("MV-26088", "S202", "305B"),
        ]
        for stage, vessel in [("seed2", seed_no), ("turn", ferment_no)]
    ]
    actual = FermentationBatchActual(
        product_code="MV", batch_no=number, dump_date=day, yield_kg=32
    )
    daily = dict(
        date=day.isoformat(), events=[], changes=[], anomalies=[], status="normal"
    )
    rows = build_tracking([daily], events, {number: actual}, date_from=day, date_to=day)
    summary = dict(
        batches=rows, days=[daily], date_from=day.isoformat(), date_to=day.isoformat()
    )
    filter_tracking(
        summary,
        [],
        batch_no="",
        seed_tank_no=seed,
        ferment_tank_no=ferment,
        only_pending=False,
        hide_blank=False,
    )
    assert (
        sorted({e["batch_no"] for r in summary["batches"] for e in r["events"]})
        == expected
    )
    assert len(summary["days"]) == len(summary["batches"]) == len(expected)
    if expected:
        assert summary["batches"][0]["yield_kg"] == 32
