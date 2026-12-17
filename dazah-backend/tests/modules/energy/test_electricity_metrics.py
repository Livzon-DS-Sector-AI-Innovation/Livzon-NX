from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.modules.agent.runtime_query_evidence import (
    parse_query_sources,
    source_with_metrics,
)
from app.modules.energy import metrics
from app.modules.energy.ledger_schemas import (
    WorkbookCell,
    WorkbookColumn,
    WorkbookDay,
    WorkbookReport,
)
from app.modules.energy.metrics import (
    ElectricityAnalysis,
    ForecastQuery,
    electricity,
    estimate,
)
from app.platform.identity.models import User
from app.shared.metric_history import PeriodQuery, last, shift


def book(month, amount=10, unit="kWh"):
    rows = [
        WorkbookDay(
            date=month.replace(day=i),
            cells={"6": WorkbookCell(status="complete", value=Decimal(amount))},
        )
        for i in range(1, last(month).day + 1)
    ]
    return WorkbookReport(
        year=month.year,
        month=month.month,
        dataset="日用量",
        columns=[
            WorkbookColumn(
                key="6",
                label="电日用量",
                unit=unit,
                value_kind="usage",
                quantity_kind="electricity",
            )
        ],
        rows=rows,
        available_count=len(rows),
        expected_count=len(rows),
    )


def test_forecast_guardrails_and_leap_month():
    target = date(2024, 4, 1)
    months = [book(shift(target, n)) for n in (-4, -3, -2)]

    def values():
        return [electricity(b, target)[0] for b in months]

    assert values()[-1].valid == 29 and estimate(values(), target) == 300
    assert estimate(values()[:2], target) is None
    assert electricity(months[-1], date(2024, 2, 29))[0].status == "partial"
    months[0].columns[0].unit = "MWh"
    assert estimate(values(), target) is None
    months[0].columns[0].unit = ""
    assert values()[0].status == "invalid" and values()[0].values["用电量"] == 310
    assert estimate(values(), target) is None
    months[0].columns[0].unit = "kWh"
    months[0].columns[0].label = "蒸汽"
    assert values()[0].values["用电量"] is None and estimate(values(), target) is None
    months[0].columns[0].label = "电日用量"
    months[0].rows.pop()
    assert (
        values()[0].missing_dates == [date(2023, 12, 31)]
        and estimate(values(), target) is None
    )
    months[0].rows.append(months[0].rows[0])
    assert values()[0].status == "invalid" and values()[0].valid == 29
    months[1].rows[0].cells["6"].value = Decimal(-5)
    assert values()[1].status == "invalid"


@pytest.mark.asyncio
async def test_prediction_rolling_origin_history_and_reconciliation(
    db_session, monkeypatch
):
    actor = User(name="能源分析", tenant_key=uuid4().hex, role="admin")
    db_session.add(actor)
    await db_session.flush()
    service = ElectricityAnalysis(db_session, actor)
    current = date(2024, 1, 15)
    monkeypatch.setattr(metrics, "today", lambda: current)
    monkeypatch.setattr("app.shared.metric_history.today", lambda: current)
    queried = []

    async def load(year, month, dataset):
        assert dataset == "日用量"
        queried.append(date(year, month, 1))
        return book(date(year, month, 1), amount=0 if month == 2 else 10)

    monkeypatch.setattr(service.workbook, "report", load)
    forecast = await service.forecast(ForecastQuery())
    row = forecast.rows[0]
    assert max(queried) == date(2023, 12, 1)
    assert row.month == date(2024, 2, 1) and row.values["预测用电量"] == 290
    assert row.values["回测样本数"] == 3 and row.values["回测MAE"] == 0
    assert (await service.forecast(ForecastQuery())).rows == [row]
    source = source_with_metrics(
        {
            "facts": forecast.model_dump_json(),
            "query_source": {
                "operation": "energy.get_electricity_forecast",
                "result_kind": "statistics",
            },
        }
    )
    assert parse_query_sources([source])[0].metrics == [row]
    current = date(2024, 3, 2)
    await service.trend(PeriodQuery(end_month=row.month, months=1))
    errors = await service.forecast(ForecastQuery(mode="errors", end_month=row.month))
    assert errors.total == 1 and errors.rows[0].basis[0] == row.revision
    assert errors.rows[0].values["绝对误差"] == 290
    assert errors.rows[0].values["绝对百分比误差(%)"] is None

    async def unitless(year, month, dataset):
        return book(date(year, month, 1), unit="")

    monkeypatch.setattr(service.workbook, "report", unitless)
    blocked = (await service.forecast(ForecastQuery())).rows[0]
    assert blocked.values["预测用电量"] is None
    assert "原表小计 290" in blocked.issues[-1]

    async def unavailable(*args):
        raise HTTPException(503, "private")

    monkeypatch.setattr(service.workbook, "report", unavailable)
    rejected = await service.forecast(ForecastQuery())
    assert rejected.rows[0].status == "unavailable"
    assert rejected.rows[0].values["预测用电量"] is None
    assert "private" not in rejected.model_dump_json()
    assert (await service.forecast(ForecastQuery(mode="versions"))).rows == [row]
    latest = await service.history.latest("forecast")
    assert latest and latest.status == "unavailable"
    assert (
        await service.forecast(ForecastQuery(mode="versions", end_month=row.month))
    ).rows == [row]


@pytest.mark.asyncio
async def test_backtest_uses_three_verifiable_origins_despite_gap(
    db_session, monkeypatch
):
    actor = User(name="回测", tenant_key=uuid4().hex, role="admin")
    db_session.add(actor)
    await db_session.flush()
    service = ElectricityAnalysis(db_session, actor)
    monkeypatch.setattr(metrics, "today", lambda: date(2024, 1, 10))

    async def report(year, month, dataset):
        result = book(date(year, month, 1))
        if year == 2023 and month == 9:
            result.rows.pop()
        return result

    monkeypatch.setattr(service.workbook, "report", report)
    row = (await service.forecast(ForecastQuery())).rows[0]
    assert row.values["回测样本数"] == row.values["百分比误差样本数"] == 3
    assert row.values["预测用电量"] == 290
    assert len(row.basis) > 7
