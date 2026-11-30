from datetime import date
from unittest.mock import AsyncMock

import pytest

from app.core.exceptions import AppException
from app.modules.energy.ledger_schemas import (
    WorkbookCell,
    WorkbookColumn,
    WorkbookDay,
    WorkbookReport,
)
from app.modules.energy.ledger_service import EnergyLedgerService
from app.modules.energy.ledger_workbook import EnergyWorkbookService


@pytest.mark.asyncio
async def test_monthly_report_uses_only_valid_workbook_values(monkeypatch):
    workbook = EnergyWorkbookService(EnergyLedgerService(AsyncMock()))
    electricity = WorkbookColumn(
        key="6",
        label="电量",
        unit="kWh",
        value_kind="usage",
        quantity_kind="electricity",
    )
    ratio = WorkbookColumn(
        key="5",
        label="外供蒸汽占比",
        unit="%",
        value_kind="usage",
        quantity_kind="ratio",
    )
    rows = [
        WorkbookDay(
            date=date(2026, 10, day),
            cells={
                "6": WorkbookCell(
                    value="0" if day == 1 else "12.30",
                    status="pending_review" if day == 31 else "adjusted",
                ),
                "5": WorkbookCell(value="20", status="complete"),
            },
        )
        for day in range(1, 32)
    ]
    report = AsyncMock(
        return_value=WorkbookReport(
            year=2026,
            month=10,
            dataset="日用量",
            columns=[ratio, electricity],
            rows=rows,
            available_count=61,
            expected_count=62,
        )
    )
    monkeypatch.setattr(workbook, "report", report)

    result = await workbook.monthly_summary(2026, 10, "日用量")

    report.assert_awaited_once_with(2026, 10, "日用量")
    share, energy = result.columns
    assert share.subtotal is None
    assert share.latest_value == 20
    assert energy.unit == "kWh"
    assert energy.available_days == 30
    assert energy.expected_days == 31
    assert energy.status == "partial"
    assert str(energy.subtotal) == "356.70"
    assert energy.latest_date == date(2026, 10, 30)


@pytest.mark.asyncio
async def test_monthly_report_distinguishes_zero_from_missing_data(monkeypatch):
    workbook = EnergyWorkbookService(EnergyLedgerService(AsyncMock()))
    columns = [
        WorkbookColumn(
            key=key,
            label=label,
            unit="kWh",
            value_kind="usage",
            quantity_kind="electricity",
        )
        for key, label in (("2", "一车间"), ("3", "二车间"))
    ]
    rows = [
        WorkbookDay(
            date=date(2026, 10, day),
            cells={
                "2": WorkbookCell(value="0", status="complete"),
                "3": WorkbookCell(status="missing_reading"),
            },
        )
        for day in range(1, 32)
    ]
    monkeypatch.setattr(
        workbook,
        "report",
        AsyncMock(
            return_value=WorkbookReport(
                year=2026,
                month=10,
                dataset="电量",
                columns=columns,
                rows=rows,
                available_count=31,
                expected_count=62,
            )
        ),
    )

    first = await workbook.monthly_summary(2026, 10, "电量", column_key="2")
    assert first.columns[0].status == "complete"
    assert first.columns[0].subtotal == 0

    second = await workbook.monthly_summary(2026, 10, "电量", page=2, page_size=1)
    assert second.total_columns == 2
    assert second.columns[0].status == "no_data"
    assert second.columns[0].subtotal is None

    with pytest.raises(AppException, match="该月报中没有指定列"):
        await workbook.monthly_summary(2026, 10, "电量", column_key="4")
