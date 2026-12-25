from datetime import date
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.modules.production import insight_extraction as ex
from app.modules.production.inquiry_schemas import (
    InquiryPeriod,
    InquiryPlan,
    InquiryRow,
)
from app.modules.production.insight_question import validated_question
from app.modules.production.insight_scope import resolve

DR = resolve("201-3", "DR")
MC = resolve("201-2-mc", "MC")
FA = resolve("203", "FA")
MV = resolve("pending-extract", "MV")
TODAY = date(2025, 1, 15)


@pytest.mark.parametrize(
    "scope,value,match",
    [
        (DR, "201二车间（DR）", True),
        (DR, "201-2-mc", False),
        (DR, "201三车间", False),
        (DR, "201-3", False),
        (DR, "201-2-dr", True),
        (MC, "201二车间（MC）", True),
        (MC, "201-2-dr", False),
        (MC, "201-3", False),
        (MC, "201二车间", True),
        (FA, "203车间", True),
        (FA, "203三车间", False),
        (FA, "203-3", False),
        (FA, "103", False),
        (FA, "", False),
        (MV, "提炼车间", True),
        (MV, "", True),
        (MV, "103发酵车间", False),
        (MV, "101-2", False),
        (MV, "201-2-dr", False),
    ],
)
def test_matching(scope, value, match):
    assert ex.in_area(scope, value) is match


def test_dr_uses_workshop_name_not_legacy_route():
    assert "201二车间（DR）" in DR.label
    assert validated_question("查询201二车间（DR）的入库总账", DR)
    for text in ("查询201三车间的入库量", "201二车间（MC）的入库量", "看发酵产量"):
        with pytest.raises(HTTPException):
            validated_question(text, DR)


def test_periods_with_actual_block_and_fallback(monkeypatch):
    periods = ex.Periods("DR", [[["block"]]])
    monkeypatch.setattr(
        ex.board,
        "current_period",
        lambda rows, day, product: (
            (date(2024, 12, 28), date(2025, 1, 25)) if day.month == 1 else None
        ),
    )
    assert periods.bounds(TODAY) == (date(2024, 12, 28), date(2025, 1, 25))
    assert periods.month(date(2025, 1, 26)) == date(2025, 2, 1)
    assert periods.month(date(2024, 12, 28)) == date(2025, 1, 1)
    assert periods.month(date(2024, 2, 29)) == date(2024, 3, 1)
    assert ex.rates(0, 0) == (None, None)
    assert ex.rates(1, 1.1) == (110, 0)
    assert ex.rates(1, 0) == (0, 1)


def test_month_and_comparison_follow_ledger_boundaries():
    plan = InquiryPlan(
        datasets=["finished"],
        start="2025-01-01",
        end="2025-01-31",
        compare=InquiryPeriod(start="2024-01-01", end="2024-01-31"),
    )
    ex.align_extraction(plan, "今年1月入库完成率与去年同期，按月", None, TODAY)
    data = ex.Ledgers()
    for year, amount in [(2025, 55), (2024, 10)]:
        data.rows["extract_plan"].append(
            InquiryRow(kind="计划", day=date(year, 1, 1), kg=100)
        )
        data.rows["finished"].append(
            InquiryRow(kind="入库", day=date(year - 1, 12, 27), kg=amount)
        )
    data.rows["finished"].append(InquiryRow(kind="入库", day=date(2025, 1, 16), kg=123))
    tables = ex.extraction_tables(data, ex.Periods("MV", []), plan, TODAY)
    lines = ex.completion_lines(tables)
    assert "55.00%" in lines[0] and "10.00%" in lines[1]
    assert tables[2].groups[0].label == "2025-01"
    next_plan = InquiryPlan(datasets=["finished"])
    ex.align_extraction(next_plan, "这些入库明细呢", plan, TODAY)
    assert next_plan.datasets == ["confirmed"] and next_plan.compare == plan.compare


@pytest.mark.parametrize(
    "args",
    [
        {"tanks": ["304A"]},
        {"batches": ["FA26001"]},
        {"latest": 3},
        {"stage": "dump"},
        {"order": "lowest"},
    ],
)
def test_never_compare_filtered_records_to_entire_plan(args):
    plan = InquiryPlan(datasets=["finished"], **args)
    with pytest.raises(HTTPException) as err:
        ex.align_extraction(plan, "入库完成率", None, TODAY)
    assert err.value.status_code == 422


def test_quick_prompts_use_the_current_accounting_period():
    plan = InquiryPlan(datasets=["confirmed"])
    ex.align_extraction(
        plan, "本期还有哪些未确认的成品入库明细？按批号列出。", None, TODAY
    )
    assert plan.datasets == ["unconfirmed"] and plan.start == date(2025, 1, 1)
    plan = InquiryPlan(datasets=["finished"])
    ex.align_extraction(
        plan,
        "本期提炼计划、计划表实际完成量和成品入库总账分别是多少？入库完成率和计划缺口是多少？",
        None,
        TODAY,
    )
    assert plan.datasets == ["extract_plan", "reported", "finished"]


def test_not_enough_data_for_monthly_comparison():
    plan = InquiryPlan(datasets=["extract_plan", "finished"], group="month")
    data = ex.Ledgers()
    data.rows["extract_plan"] = [
        InquiryRow(kind="计划", day=date(2024, month, 1), kg=100) for month in (1, 2)
    ]
    data.rows["finished"] = [InquiryRow(kind="入库", day=date(2024, 1, 11), kg=50)]
    tables = ex.extraction_tables(data, ex.Periods("MV", []), plan, TODAY)
    summary = "".join(ex.completion_lines(tables))
    assert "25.00%" not in summary
    assert "2024-01 完成率 50.00%" in summary and "2024-02 缺少可比数据" in summary


def test_calendar_and_filters():
    plan = InquiryPlan(datasets=["finished"])
    ex.align_extraction(plan, "本月按自然月统计入库总账", None, date(2024, 12, 27))
    assert plan.start == date(2024, 12, 1) and plan.end == date(2024, 12, 31)
    ex.align_extraction(plan, "本月按扎账统计入库总账", None, date(2024, 12, 27))
    assert plan.start == date(2025, 1, 1)
    plan = InquiryPlan(datasets=["finished"], start="2025-01-11", end="2025-01-22")
    ex.align_extraction(plan, "1月11日至1月22日", None, TODAY)
    assert plan.calendar == "natural"
    with pytest.raises(HTTPException):
        ex.align_extraction(
            InquiryPlan(datasets=["finished"], batches=["FA26001"]),
            "查总账",
            None,
            TODAY,
        )


@pytest.mark.parametrize("halted", [True, False])
async def test_halted_and_unbound_do_not_create_false_progress_alerts(
    monkeypatch, halted
):
    data = ex.Ledgers()
    monkeypatch.setattr(ex, "read_ledgers", AsyncMock(return_value=data))
    monkeypatch.setattr(
        ex, "read_periods", AsyncMock(return_value=ex.Periods("MV", []))
    )
    monkeypatch.setattr(
        ex.board, "get_line_halted_map", AsyncMock(return_value={"MV": halted})
    )
    signals, overview, _ = await ex.overview(None, MV, TODAY)
    assert not signals and overview.pending is None and overview.completion is None
    data.rows["extract_plan"].append(InquiryRow(day=TODAY, kind="计划", kg=100))
    data.rows["finished"].append(InquiryRow(day=TODAY, kind="入库", kg=1))
    signals, overview, _ = await ex.overview(None, MV, TODAY)
    assert bool(signals) is not halted
    assert overview.completion == 1
