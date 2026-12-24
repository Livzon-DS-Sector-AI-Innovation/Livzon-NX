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


async def test_plan_aliases_are_bounded_and_retry_uses_only_schema(monkeypatch):
    import pytest
    from fastapi import HTTPException

    from app.modules.production import inquiry_model as model

    mock = AsyncMock()
    monkeypatch.setattr(model, "llm_client", SimpleNamespace(chat_json=mock))
    good = {"datasets": ["output"], "latest": 5}
    for raw in [{"limit": 5}, {"top_n": 5}, {"limit": 5, "latest": 5}]:
        mock.return_value = {"datasets": ["output"], **raw}
        assert (
            await model.plan_query("最近5批", [], ["output"], date.today())
        ).latest == 5
    mock.side_effect = [{"datasets": ["output"], "sort_by": "bad value"}, good]
    assert (await model.plan_query("最近5批", [], ["output"], date.today())).latest == 5
    assert "bad value" not in str(mock.await_args)
    for bad in (
        {"limit": True},
        {"limit": 501},
        {"limit": 2, "latest": 5},
        {"limit": "5"},
        {"sql": "x"},
    ):
        mock.reset_mock()
        mock.side_effect = [{"datasets": ["output"], **bad}] * 2
        with pytest.raises(HTTPException) as err:
            await model.plan_query("最近5批", [], ["output"], date.today())
        assert err.value.status_code == 502 and mock.await_count <= 2
    mock.side_effect = [{"datasets": ["equipment"], "limit": 5}]
    with pytest.raises(HTTPException) as err:
        await model.plan_query("最近5批", [], ["output"], date.today())
    assert err.value.status_code == 403


def test_trim_is_scoped_rejects_ambiguity_and_supports_followup():
    import pytest
    from fastapi import HTTPException

    from app.modules.production.inquiry_schemas import InquiryAnswer

    plan = InquiryPlan(datasets=["output"], latest=5)

    def result(values):
        rows = [
            InquiryRow(day=date(2026, 1, 1), batch=f"FA1200{i}", kg=v, kind="已登记")
            for i, v in enumerate(values)
        ]
        return InquiryAnswer(
            plan=plan,
            tables=[data.summarize("output", rows, plan, plan, False)],
            summary="",
            interpretation="",
        )

    prev = result([1, 2, 3, 4, 5])
    for wording in (
        "这五批去掉最高和最低各一批",
        "剔除最大值和最小值",
        "再去掉最低和最高的呢",
    ):
        trimmed = data.exclude_previous(prev, wording)
        assert trimmed and trimmed[1][0].stats.total == 9
    for wording in (
        "别去掉最高和最低",
        "不要排除最高批",
        "换到上月，去掉最高和最低",
        "最高和最低分别是哪一批？",
    ):
        assert data.exclude_previous(prev, wording) is None
    for values in ([1, 2], [1, 1, 2, 4, 5], [1, 2, 3, 5, 5], [2, 2, 2]):
        with pytest.raises(HTTPException) as err:
            data.exclude_previous(result(values), "去掉最高和最低各一批")
        assert err.value.status_code == 422
    remaining = data.exclude_previous(prev, "只去掉最高的一批")
    assert remaining and remaining[1][0].stats.total == 10
    prev.plan, prev.tables = remaining
    rest = data.exclude_previous(prev, "再去掉最低的一批")
    assert rest and rest[1][0].stats.total == 9 and rest[1][0].stats.count == 3


def test_exclusion_stops_before_followup_metrics():
    from app.modules.production.inquiry_schemas import InquiryAnswer

    plan = InquiryPlan(datasets=["output"], latest=5)
    rows = [
        InquiryRow(day=date(2026, 1, i), batch=f"FA2200{i}", kind="已登记", kg=i)
        for i in range(1, 6)
    ]
    prev = InquiryAnswer(
        plan=plan,
        tables=[data.summarize("output", rows, plan, plan, False)],
        summary="",
        interpretation="",
    )
    for question, excluded in (
        ("这5批去掉 FA22003 后最高和最低各是多少？", {3}),
        ("去掉最高的一批之后最低是哪一批？", {5}),
        ("这5批先去掉 FA22003，剩下的实际罐号分别是？", {3}),
        ("去掉 FA22003 后剩下这4批的实际罐号呢？", {3}),
        ("去掉 FA22003，再去掉最高的一批", {3, 5}),
        ("去掉 FA22005，再去掉最高的一批", {4, 5}),
        ("去掉最高的一批，再去掉最低的一批", {1, 5}),
    ):
        scoped = data.exclude_previous(prev, question)
        assert scoped is not None, question
        table = scoped[1][0]
        assert {r.kg for r in table.rows} == set(range(1, 6)) - excluded, question
        assert table.stats.total == 15 - sum(excluded)
    assert data.exclude_previous(prev, "这5批排除 FA22003 后只看 304A 罐") is None


async def test_model_cannot_invent_missing_tanks_amounts_or_rankings(monkeypatch):
    from app.modules.production import inquiry_model as model

    mock = AsyncMock(
        return_value={"text": "所有批次实际罐号均完整，最高 FA00000，产量 999 kg。"}
    )
    monkeypatch.setattr(model, "llm_client", SimpleNamespace(chat_json=mock))
    rows = [
        InquiryRow(
            day=date(2026, 1, 1), batch=f"FA1400{i}", kg=v, kind="已登记", tank=t
        )
        for i, (v, t) in enumerate([(1.25, "304A"), (0, ""), (3.9, "")])
    ]
    plan = InquiryPlan(datasets=["output"])
    table = data.summarize("output", rows, plan, plan, False)
    msg = await model.explain("实际罐号分别是什么，最高和最低相差多少？", plan, [table])
    assert "999" not in msg and "FA00000" not in msg and "均完整" not in msg
    assert "2 批" in msg and "304A" in msg and "零产量" in msg
    assert "FA14002" in msg and "FA14001" in msg and "3.90" in msg


def test_overlap_exclusion_uses_union_and_keeps_date_labels():
    import pytest
    from fastapi import HTTPException

    from app.modules.production.inquiry_schemas import InquiryAnswer

    plan = InquiryPlan.model_validate(
        {
            "datasets": ["output"],
            "start": "2026-01-02",
            "end": "2026-01-04",
            "compare": {"start": "2026-01-01", "end": "2026-01-02"},
        }
    )
    rows = [
        InquiryRow(day=date(2026, 1, i), batch=f"FA2200{i}", kg=i, kind="已登记")
        for i in range(1, 5)
    ]
    previous = InquiryAnswer(
        plan=plan,
        tables=[
            data.summarize("output", rows, plan, plan, False),
            data.summarize("output", rows, plan, plan.compare, True),
        ],
        summary="",
        interpretation="",
    )
    joined = data.exclude_previous(previous, "上面两组的实际罐号分别是什么？")
    assert joined and joined[1][0].stats.total == 10 and joined[1][0].stats.count == 4
    label = joined[1][0].stats.label
    assert "2026-01-01" in label and "2026-01-04" in label
    assert data.exclude_previous(previous, "只看本期这3批的产量") is None
    assert data.exclude_previous(previous, "这两组里只查 304A") is None
    assert data.exclude_previous(previous, "这两组换成去年同期") is None
    previous.tables[1].rows.pop()
    with pytest.raises(HTTPException) as e:
        data.exclude_previous(previous, "上面两组的这4批实际罐号呢")
    assert e.value.status_code == 422


async def test_trim_direct_query_takes_latest_before_excluding(monkeypatch):
    from app.modules.production import inquiry_model as model

    async def seed(db, auth, plan, now, rows):
        rows["output"].extend(
            [
                InquiryRow(
                    day=date(2025, 1, i), batch=f"FA3310{i}", kind="已登记", kg=i
                )
                for i in range(1, 7)
            ]
        )

    monkeypatch.setattr(data, "_production", seed)
    plan = InquiryPlan(datasets=["output"], latest=5)
    now = datetime(2025, 1, 9, tzinfo=BEIJING)
    tables = await data.query(
        None, None, plan, now, question="最近5批去掉最高和最低各一批"
    )
    assert plan.latest is None and set(plan.batches) == {
        "FA33103",
        "FA33104",
        "FA33105",
    }
    assert tables[0].stats.total == 12 and tables[0].stats.count == 3
    call = AsyncMock(return_value={"text": "逐批,捏造的内容,高低"})
    monkeypatch.setattr(model, "llm_client", SimpleNamespace(chat_json=call))
    answer = await model.explain("剩下的呢", plan, tables)
    assert "捏造" not in answer and "FA33104" in answer and "12.00" in answer
    assert "FA33106" not in answer and "FA33102" not in answer


def test_snapshot_does_not_silently_ignore_a_mismatched_count_or_negation():
    import pytest
    from fastapi import HTTPException

    from app.modules.production.inquiry_schemas import InquiryAnswer

    plan = InquiryPlan(datasets=["output"])
    rows = [
        InquiryRow(day=date(2025, 1, i), batch=f"FA1210{i}", kind="已登记", kg=i)
        for i in range(1, 5)
    ]
    previous = InquiryAnswer(
        plan=plan,
        tables=[data.summarize("output", rows, plan, plan, False)],
        summary="",
        interpretation="",
    )
    assert data.exclude_previous(previous, "这4批不要去掉最高最低") is None
    assert data.exclude_previous(previous, "这4批的检修情况") is None
    with pytest.raises(HTTPException) as exc:
        data.exclude_previous(previous, "这5批中去掉最高和最低")
    assert exc.value.status_code == 422
    with pytest.raises(HTTPException) as exc:
        data.exclude_previous(previous, "去掉最高和最低后剩下这3批呢")
    assert exc.value.status_code == 422


async def test_explicit_schedule_stage_overrides_omitted_model_filter(monkeypatch):
    from app.modules.production import inquiry_model
    from app.modules.production.insight_scope import resolve

    chat = AsyncMock(return_value={"datasets": ["schedule"], "latest": 5})
    monkeypatch.setattr(inquiry_model, "llm_client", SimpleNamespace(chat_json=chat))
    for product, question, expected in [
        ("MC", "查最近5条排产放罐安排，按批号列出。", "dump"),
        ("DR", "查一下2026年12月正式批次的计划放罐安排，列明细。", "dump"),
        ("MC", "哪些批号有二级种子安排？", "seed2"),
        ("MC", "种子、发酵和放罐的排产安排", None),
        ("DR", "查全部阶段的排产", None),
    ]:
        scope = resolve("101-2" if product == "MC" else "102-1", product)
        plan = await inquiry_model.plan_query(
            question, [], ["schedule"], date.today(), scope
        )
        assert plan.stage == expected


def test_composite_entries_do_not_claim_per_batch_yield():
    from app.modules.production.inquiry_facts import output_facts

    plan = InquiryPlan(datasets=["output"])
    rows = [InquiryRow(day=date.today(), batch="MV-25001/002", kg=500, kind="已登记")]
    table = data.summarize("output", rows, plan, plan, False)
    facts = output_facts(plan, [table])
    assert "1 条" in facts["概况"] and "平均每批" not in facts["概况"]
    assert "单批" in facts["核对"]
