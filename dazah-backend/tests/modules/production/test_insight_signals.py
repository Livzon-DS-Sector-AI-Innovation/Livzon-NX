from datetime import date, timedelta
from unittest.mock import AsyncMock

import pytest

from app.modules.production import insight_signals as rules
from app.modules.production.insight_schemas import Observation
from app.modules.production.schedule_planned_events import DUMP, FERMENT, PlannedEvent

TODAY = date(2026, 12, 21)


def output(i, kg):
    return Observation(day=TODAY - timedelta(days=10 - i), batch=f"FA263{i:02}", kg=kg)


def event(i, tank="304A", stage=DUMP):
    point = output(i, 1)
    return PlannedEvent(stage, point.batch, tank, point.day)


def test_decrease_requires_consecutive_single_tank_and_time_order():
    actuals = [output(i, 200 - i) for i in range(4)]
    dumps = [event(i) for i in range(4)]
    (trend,) = rules.production_signals(actuals, list(reversed(dumps)), TODAY)
    assert trend.kind == "产量波动" and trend.target == "304A"
    assert trend.points == actuals and "1.50%" in trend.title
    assert not rules.production_signals(actuals, [*dumps[:3], event(3, "301A")], TODAY)
    for replacement in (
        output(2, 199),
        output(2, 204),
        output(2, 198).model_copy(update={"day": actuals[1].day}),
    ):
        assert not rules.production_signals(
            [*actuals[:2], replacement, actuals[3]], dumps, TODAY
        )
    (missing,) = rules.production_signals(actuals[1:], dumps, TODAY)
    assert missing.kind == "产量漏报"
    (duplicate,) = rules.production_signals(
        actuals, [*dumps, event(2, "甲 <不确定>")], TODAY
    )
    assert duplicate.kind == "重复排产"
    assert "罐号待核对" in duplicate.evidence[-1]


def test_inclusive_boundaries_and_outliers_do_not_contaminate_median():
    assert not rules.production_signals([], [event(10), event(11)], TODAY)
    values = [100, 100, 100, 100, 100, 50, 200, 0, 201, 49]
    signals = rules.production_signals(
        [output(i, kg) for i, kg in enumerate(values)], [], TODAY
    )
    assert [s.points[0].kg for s in signals] == [0, 201, 49]
    assert all(s.baseline == 100 and len(s.evidence) == 2 for s in signals)


async def test_risk_only_on_matching_next_planned_ferment_and_dated_repairs(
    monkeypatch,
):
    from datetime import datetime

    at = datetime(2026, 12, 20, 23, tzinfo=rules.BEIJING)
    query = AsyncMock(
        return_value=(
            [("304A", at)],
            [("304A", TODAY)] * 2
            + [("305A", TODAY), ("305A", TODAY + timedelta(days=1))],
        )
    )
    monkeypatch.setattr(rules, "workshop_equipment_dates", query)
    events = [
        event(11, stage=FERMENT),
        event(11),
        event(12, "305A", FERMENT),
        event(9, stage=FERMENT),
    ]
    stop, repairs = await rules.equipment_signals(None, None, events, TODAY)
    assert stop.kind == "计划风险" and "FA26311" in stop.title
    assert repairs.kind == "检修记录" and "2 条" in repairs.title
    assert query.await_args.args[2:] == (
        "103",
        {"304A", "305A"},
        TODAY - timedelta(days=29),
    )


@pytest.mark.parametrize("bad", [ValueError, IndexError, TypeError])
async def test_corrupt_plan_keeps_actuals_but_never_makes_up_schedule(monkeypatch, bad):
    monkeypatch.setattr(rules, "load_latest_archive", AsyncMock(return_value=None))

    def fail(*args):
        raise bad()

    monkeypatch.setattr(rules, "planned_dumps", fail)
    db = AsyncMock()
    db.execute.return_value = [
        ("FA26303", TODAY, 0),
        ("LV26303", TODAY, 0),
        ("FA26304", TODAY, float("nan")),
    ]
    signals, plan, total = await rules.collect(db, None, ["production"], TODAY)
    assert not plan and total == 1 and signals[0].target == "FA26303"
