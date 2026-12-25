from datetime import date
from decimal import Decimal
from unittest.mock import AsyncMock, Mock

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.core.response import success_response
from app.modules.energy import ledger_api
from app.modules.energy.ledger_numbers import NumberMonth
from app.modules.energy.ledger_schemas import (
    EnergyApiResponse,
    UsageReview,
    UsageReviewPeriod,
    WorkbookReport,
)
from app.modules.energy.ledger_source_workbook import SourceSheet, SourceWorkbook
from app.modules.energy.ledger_workbook import EnergyWorkbookService


def test_formula_reuse_keeps_references_and_nested_evidence_isolated() -> None:
    book = SourceWorkbook(
        {"S": SourceSheet(["a", "b"], [[3, "=A1/3"], [6, "=A2/3"]], {})}
    )
    first = book.result("S", "B1")
    second = book.result("S", "B2")
    assert first.value == Decimal(1) and second.value == Decimal(2)
    assert len(book._expressions) == 1
    assert second.provenance["sources"][0]["cell"] == "A2"
    first.provenance["sources"][0]["cell"] = "changed"
    first.value = None
    reread = book.result("S", "B1")
    assert reread.value == Decimal(1)
    assert reread.provenance["sources"][0]["cell"] == "A1"
    assert book.result("S", "A1").value == Decimal(3)


def test_many_expressions_keep_cache_bounded_and_detect_cycles() -> None:
    rows = [[f"={i}+1"] for i in range(80)] + [["=A81"]]
    book = SourceWorkbook({"S": SourceSheet(["a"], rows, {})})
    for i in range(1, 81):
        assert book.result("S", f"A{i}").value == i
    assert len(book._expressions) == 64
    assert book.result("S", "A81").status == "source_formula_cycle"


async def test_report_keeps_review_order_aliases_and_wire_format(monkeypatch) -> None:
    workbook = EnergyWorkbookService(Mock())
    workbook.loaded = (2026, 2)
    workbook.number_months[2026, 2] = NumberMonth(2026, 2, [])
    workbook.headers["日用量"] = ["日期", "水", "电"]
    day = date(2026, 2, 1)
    workbook.reviews = [
        UsageReview(
            dataset=name,
            column=2,
            periods=[
                UsageReviewPeriod(
                    start_date=day,
                    end_date=day,
                    reason=name,
                    source="原表",
                    reported_values={day: Decimal("1.200")},
                )
            ],
        )
        for name in ("日总量", "蒸汽量", "日用量")
    ]
    report = await workbook.base_report(2026, 2, "日用量")
    review = report.rows[0].cells["2"]
    assert review.status == "pending_review" and review.value is None
    evidence = review.provenance["review"]
    assert [item["reason"] for item in evidence] == ["日总量", "日用量"]
    assert report.rows[0].cells["3"].status != "pending_review"
    assert report.rows[1].cells["2"].status != "pending_review"
    report.rows[1].cells["2"].value = Decimal("1.20000000")
    report._source_headers = ["private"]
    monkeypatch.setattr(EnergyWorkbookService, "report", AsyncMock(return_value=report))
    api = FastAPI()
    api.include_router(ledger_api.router)
    api.dependency_overrides[ledger_api.ledger_service] = lambda: Mock()
    async with AsyncClient(
        transport=ASGITransport(app=api), base_url="http://test"
    ) as client:
        params = {"year": 2026, "month": 2, "dataset": "日用量"}
        response = await client.get("/reporting/workbook", params=params)
        invalid = await client.get(
            "/reporting/workbook", params={**params, "month": 13}
        )
    assert response.status_code == 200 and invalid.status_code == 422
    assert response.headers["content-type"] == "application/json"
    assert response.content == success_response(report.model_dump(mode="json")).body
    parsed = EnergyApiResponse[WorkbookReport].model_validate_json(response.content)
    assert parsed.data.rows[1].cells["2"].value == Decimal("1.20000000")
    assert "private" not in response.text


async def test_month_read_snapshot_tracks_payload_and_isolates_cells(monkeypatch):
    import asyncio
    import json
    import threading
    from uuid import uuid4

    from app.modules.energy import ledger_numbers as numbers

    db = AsyncMock()
    batch_id = uuid4()
    calls = []
    original = numbers._monthly_sources

    def observe(*args):
        calls.append(threading.get_ident())
        return original(*args)

    monkeypatch.setattr(numbers, "_monthly_sources", observe)
    sheet = {
        "name": "Example",
        "headers": ["date", "reading"],
        "cells": [{"column": 2, "date": "2026-07-01", "value": "3.20"}],
    }

    def save():
        rows = [(batch_id, json.dumps({"sheets": [sheet]}))]
        db.execute.return_value = Mock(all=Mock(return_value=rows))

    save()
    try:
        first, second = await asyncio.gather(
            numbers.read_number_month(db, 2026, 7),
            numbers.read_number_month(db, 2026, 7),
        )
        assert len(calls) == 1 and calls[0] != threading.get_ident()
        assert not first.batches
        report = first.report("Example")
        report.rows[0].cells["2"].value = None
        report._source_headers.clear()
        fresh = second.report("Example")
        assert fresh.rows[0].cells["2"].value == Decimal("3.20")
        assert fresh._source_headers == ["date", "reading"]
        sheet["cells"][0]["value"] = "0"
        save()
        changed = await numbers.read_number_month(db, 2026, 7)
        assert changed.report("Example").rows[0].cells["2"].value == 0
        assert len(calls) == 2
        assert db.execute.await_count == 3
    finally:
        numbers._cached_snapshot.cache_clear()
