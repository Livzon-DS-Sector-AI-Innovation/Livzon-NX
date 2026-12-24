from datetime import date, datetime, time
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.modules.production import inquiry_data as data
from app.modules.production.inquiry_schemas import InquiryPlan, InquiryRow
from app.modules.production.insight_signals import BEIJING
from app.modules.production.schedule_planned_events import PlannedEvent, ProductPlan


def test_all_history_period_zero_missing_and_summary_before_slicing():
    rows = [
        InquiryRow(
            day=date(2021, 1, 1),
            batch=f"FA{i + 10000}",
            tank="302A",
            kind="登记",
            kg=i / 10,
        )
        for i in range(205)
    ]
    rows += [InquiryRow(day=None, batch="FA30001", tank="303A", kind="缺失")]
    plan = InquiryPlan(datasets=["output"], group="month", tanks=["302A"])
    table = data.summarize("output", rows, plan, plan, False)
    assert (
        table.stats.count == 205
        and table.stats.total == 2091
        and table.stats.average == 10.2
    )
    assert len(table.rows) == 100 and table.groups[0].label == "2021-01"
    plan.latest = 3
    plan.order = "lowest"
    assert data.summarize("output", rows, plan, plan, False).stats.total == 0.3
    plan.order = "highest"
    plan.group = "tank"
    assert data.summarize("output", rows, plan, plan, False).groups[0].total == 60.9
    plan.start = date(2022, 1, 1)
    assert data.summarize("output", rows, plan, plan, False).stats.total is None


async def test_equipment_dates_and_only_due_batches(monkeypatch):
    day = date(2026, 12, 21)
    now = datetime(2026, 12, 21, 12, tzinfo=BEIJING)
    events = [
        PlannedEvent("dump", f"FA1000{i}", "302A", day, t)
        for i, t in enumerate([time(8), time(10), time(14), None])
    ]
    monkeypatch.setattr(data, "load_latest_archive", AsyncMock(return_value=None))
    monkeypatch.setattr(
        data, "planned_events", lambda *_: ProductPlan(tuple(events), frozenset())
    )
    monkeypatch.setattr(data, "planned_dumps", lambda *_: events)
    monkeypatch.setattr(
        data,
        "read_snapshot",
        AsyncMock(return_value=SimpleNamespace(links={}, rows=[])),
    )
    monkeypatch.setattr(
        data,
        "reconcile_fa450",
        lambda *_: {
            "FA10000": {
                "actual_tanks": ["304A"],
                "source_kg": 1,
                "review_reason": "罐号不一致",
            }
        },
    )
    equipment = AsyncMock(return_value=([("302A", now)], [("302A", day)]))
    monkeypatch.setattr(data, "workshop_equipment_dates", equipment)
    db = SimpleNamespace(
        scalars=AsyncMock(
            return_value=[
                SimpleNamespace(
                    batch_no="FA10000", dumped_at=None, dump_date=day, yield_kg=0
                )
            ]
        )
    )
    plan = InquiryPlan(
        datasets=["schedule", "missing", "output", "fa450", "equipment"],
        group="type",
        start=day,
        end=day,
        compare={"start": "2025-12-21", "end": "2025-12-21"},
    )
    result = await data.query(db, SimpleNamespace(actor=object()), plan, now)
    assert all(t.comparison and t.stats.count == 0 for t in result[1::2])
    schedule, missing, output, fa450, maintenance = result[::2]
    assert schedule.stats.count == 4
    assert [r.batch for r in missing.rows] == ["FA10001"]
    assert output.rows[0].tank == "304A" and output.stats.total == 0
    assert fa450.rows[0].kind == "罐号不一致"
    assert maintenance.stats.count == 2 and equipment.await_args.args[2:4] == (
        "103",
        {"302A"},
    )


def test_comparison_calculated_from_registered_amounts():
    from app.modules.production.inquiry_service import summary

    current = InquiryPlan(datasets=["output"], start=date(2026, 1, 1))
    older = InquiryPlan(datasets=["output"], end=date(2025, 12, 31))
    items = [
        InquiryRow(day=date(year, 1, 1), kind="登记", kg=value)
        for year, value in [(2025, 100), (2026, 150)]
    ]
    tables = [
        data.summarize("output", items, current, period, compare)
        for period, compare in [(current, False), (older, True)]
    ]
    assert "增加 50.00 kg" in summary(tables) and "50.00%" in summary(tables)
    tables[-1].stats.total = 0
    assert "%" not in summary(tables)
    tables[-1].stats.total = None
    assert "增加" not in summary(tables)


async def test_duplicate_plan_is_not_counted_as_multiple_missing_outputs(monkeypatch):
    today = date(2026, 12, 23)
    event = PlannedEvent("dump", "FA26330", "304A", today, time(8))
    events = [event, event, PlannedEvent("dump", "FA26331", "304A", today, time(8))]
    monkeypatch.setattr(data, "load_latest_archive", AsyncMock(return_value=None))
    monkeypatch.setattr(data, "planned_dumps", lambda *_: events)
    db = SimpleNamespace(scalars=AsyncMock(return_value=[]))
    planned, unreported = await data.query(
        db,
        SimpleNamespace(),
        InquiryPlan(datasets=["schedule", "missing"]),
        datetime(2026, 12, 23, 12, tzinfo=BEIJING),
    )
    assert planned.stats.count == 3
    assert [row.batch for row in unreported.rows] == ["FA26331"]
    assert "重复" in unreported.note


async def test_workshop_number_is_not_a_tank_or_an_inferred_filter(monkeypatch):
    from app.modules.production import inquiry_model as model

    mock = AsyncMock()
    monkeypatch.setattr(model, "llm_client", SimpleNamespace(chat_json=mock))
    today = date(2026, 12, 23)
    for question, invented, expected in (
        ("本月正式登记的产量？", ["103"], []),
        ("103车间苯丙氨酸产量", ["103"], []),
        ("103 车间 304A 罐怎么样", ["103", "304A"], ["304A"]),
        ("103号罐的记录", ["103"], ["103"]),
        ("取消罐号筛选，查全部罐的产量", ["304A"], []),
    ):
        mock.return_value = {"datasets": ["output"], "tanks": invented}
        result = await model.plan_query(question, [], ["output"], today)
        assert result.tanks == expected


async def test_explanation_uses_complete_result_or_marks_limit(monkeypatch):
    import json

    from app.modules.production import inquiry_model as model

    mock = AsyncMock(return_value={"text": "按批号统计。"})
    monkeypatch.setattr(model, "llm_client", SimpleNamespace(chat_json=mock))
    plan = InquiryPlan(datasets=["output"])
    rows = [
        InquiryRow(day=date(2026, 12, 1), batch=f"FA{41000 + i}", kind="登记", kg=i)
        for i in range(150)
    ]
    table = data.summarize("output", rows[:15], plan, plan, False)
    await model.explain("按批号统计", plan, [table])
    payload = json.loads(mock.await_args.args[0][1]["content"])["台账"][0]
    assert len(payload["rows"]) == len(payload["groups"]) == 15
    mock.reset_mock()
    table = data.summarize("output", rows, plan, plan, False)
    answer = await model.explain("按批号统计", plan, [table])
    assert "明细" in answer and "150" in answer
    mock.assert_not_awaited()


async def test_missing_period_and_zero_baseline_are_different(monkeypatch):
    from app.modules.production import inquiry_model as model
    from app.modules.production.inquiry_service import summary

    mock = AsyncMock(return_value={"text": "去年为0，增长100%"})
    monkeypatch.setattr(model, "llm_client", SimpleNamespace(chat_json=mock))
    plan = InquiryPlan.model_validate(
        {
            "datasets": ["output"],
            "start": "2026-01-01",
            "end": "2026-01-31",
            "compare": {"start": "2025-01-01", "end": "2025-01-31"},
        }
    )
    rows = [InquiryRow(day=date(2026, 1, 1), batch="FA26001", kind="登记", kg=80)]

    def pair():
        return [
            data.summarize("output", rows, plan, period, idx == 1)
            for idx, period in enumerate([plan, plan.compare])
        ]

    missing = await model.explain("同比呢", plan, pair())
    assert "无" in missing and "差额" in missing and "100%" not in missing
    assert "增加" not in summary(pair())
    rows.append(InquiryRow(day=date(2025, 1, 1), batch="FA25001", kind="登记", kg=0))
    zero = await model.explain("同比呢", plan, pair())
    assert "0" in zero and "100%" not in zero
    assert "增加 80.00 kg" in summary(pair())
    mock.assert_not_awaited()


def test_short_exclusions_are_cumulative_and_never_run_on_partial_snapshot():
    import pytest
    from fastapi import HTTPException

    from app.modules.production.inquiry_schemas import InquiryAnswer

    plan = InquiryPlan(datasets=["output"])
    rows = [
        InquiryRow(day=date(2026, 12, 10), batch=f"FA{26330 + i}", kind="已登记", kg=i)
        for i in range(110)
    ]

    def previous(n):
        return InquiryAnswer(
            plan=plan,
            tables=[data.summarize("output", rows[:n], plan, plan, False)],
            summary="",
            interpretation="",
        )

    one = previous(5)
    assert data.exclude_previous(one, "不要排除FA26332") is None
    assert data.exclude_previous(one, "换到上月，排除FA26332查询当月") is None
    narrowed = data.exclude_previous(one, "排除 FA26332")
    assert narrowed is not None
    one.plan, one.tables = narrowed
    assert one.tables[0].stats.total == 8
    again = data.exclude_previous(one, "再去掉 FA26330 和 FA26331 呢？")
    assert again is not None
    assert again[1][0].stats.count == 2 and again[1][0].stats.total == 7
    for answer in [one, previous(110)]:
        with pytest.raises(HTTPException) as error:
            data.exclude_previous(answer, "前面这些批次中排除 FA26332，还剩几批？")
        assert error.value.status_code == 422


async def test_followup_keeps_range_and_does_not_present_partial_batches(monkeypatch):
    import json

    from app.modules.production import inquiry_model as model
    from app.modules.production.inquiry_schemas import InquiryAnswer, InquiryItem

    mock = AsyncMock(
        return_value={"datasets": ["output"], "tanks": ["103", "103", "304A"]}
    )
    monkeypatch.setattr(model, "llm_client", SimpleNamespace(chat_json=mock))
    date_start = date(2026, 12, 1)
    date_end = date(2026, 12, 23)
    plan = InquiryPlan(datasets=["output"], start=date_start, end=date_end)
    for count in (15, 42):
        rows = [
            InquiryRow(day=date_start, batch=f"FA{27000 + i}", kind="登记", kg=i)
            for i in range(count)
        ]
        history = InquiryItem(
            question="查103车间12月1日到23日全部批次",
            sequence=1,
            created_at=datetime(2026, 12, 23, tzinfo=BEIJING),
            answer=InquiryAnswer(
                plan=plan,
                tables=[data.summarize("output", rows, plan, plan, False)],
                summary="统计",
                interpretation="",
            ),
        )
        result = await model.plan_query(
            "那只看304A呢？", [history], ["output"], date_end
        )
        assert result.tanks == ["304A"]
        assert (result.start, result.end) == (date_start, date_end)
        prompt = json.loads(mock.await_args.args[0][1]["content"])["最近对话"][0]
        assert len(prompt["批号"]) == (count if count <= 30 else 0)
        assert prompt["批号完整"] is (count <= 30)
    mock.return_value = {
        "datasets": ["output"],
        "start": "2026-12-01",
        "batches": ["FA26332"],
    }
    result = await model.plan_query(
        "恢复全部批次、不限日期", [history], ["output"], date_end
    )
    assert result.start is None and not result.batches


def test_do_not_apply_previous_exclusion_to_other_sources_or_changed_filters():
    from app.modules.production.inquiry_schemas import InquiryAnswer

    plain = InquiryPlan(datasets=["output"])
    rows = [
        InquiryRow(day=date(2026, 12, 1), batch=f"FA{number}", kind="已登记", kg=100)
        for number in (26331, 26332)
    ]
    previous = InquiryAnswer(
        plan=plain,
        tables=[data.summarize("output", rows, plain, plain, False)],
        summary="",
        interpretation="",
    )
    for question in (
        "排除 FA26332 后换成去年同期呢？",
        "排除 FA26332，查2025年12月的产量",
        "排除 FA26332，其他批的异常记录是什么？",
        "排除 FA26332，剩下的只看304A罐",
        "保留 FA26331，其他条件不变，不要去掉 FA26332",
    ):
        assert data.exclude_previous(previous, question) is None
    revised = data.exclude_previous(
        previous, "这两批里保留 FA26331，去掉 FA26332，还剩多少？"
    )
    assert revised is not None
    assert [row.batch for row in revised[1][0].rows] == ["FA26331"]
