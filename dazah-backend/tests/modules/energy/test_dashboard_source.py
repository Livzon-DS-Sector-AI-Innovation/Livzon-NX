"""Reference structure and live-input calculation regressions (no sample hash lock)."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from io import BytesIO
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import openpyxl
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.core.exceptions import AppException
from app.main import app_exception_handler
from app.modules.energy import ledger_api, ledger_notifications
from app.modules.energy.ledger_entry import source_fields
from app.modules.energy.ledger_imports import inspect_xlsx
from app.modules.energy.ledger_models import (
    EnergyImportBatch,
    EnergyReading,
    EnergyWorkbookEdit,
)
from app.modules.energy.ledger_schemas import (
    MeterDefinition,
    MeterResponse,
    MeterWrite,
    RuleDefinition,
    RuleTerm,
    RuleWrite,
)
from app.modules.energy.ledger_service import EnergyLedgerService
from app.modules.energy.ledger_source_policy import (
    SOURCE_CATEGORIES,
    USAGE_SHEETS,
    WORKSHOP_SHEETS,
)
from app.modules.energy.ledger_source_workbook import SourceWorkbook
from app.modules.energy.ledger_workbook import EnergyWorkbookService
from app.platform.identity.models import User
from tests.modules.energy.workbook_fixtures import seed_meter, seed_rule


def source_book(electricity=False):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "电量" if electricity else "饮用水码"
    if electricity:
        sheet.append(["日期", "总计", "西动力总", "东动力总"])
        sheet.append([date(2028, 2, 27), "=SUM(C2:D2)", 1, 2])
        sheet.append([date(2028, 2, 28), "=SUM(C3:D3)", None, None])
    else:
        sheet.append(["日期", "主表"])
        sheet.append([date(2028, 2, 27), 90])
        sheet.append([date(2028, 2, 28), 100])
        usage = book.create_sheet("饮用水量")
        usage.append(["日期", "用量"])
        usage.append([date(2028, 2, 27), "=饮用水码!B3-饮用水码!B2"])
        usage.append([date(2028, 2, 28), "=饮用水码!B4-饮用水码!B3"])
    daily = book.create_sheet("日用量")
    daily.append(["日期", "合计"])
    daily.append(
        [date(2028, 2, 27), "=SUM(电量!C2:D2)" if electricity else "=饮用水量!B2"]
    )
    output = BytesIO()
    book.save(output)
    return SourceWorkbook.from_payload(inspect_xlsx(output.getvalue(), 2028))


@pytest.mark.asyncio
@pytest.mark.parametrize("monthly_import", [False, True])
async def test_archived_workshop_results_follow_confirmed_sources(
    db_session, monthly_import
):
    first, second = date(2096, 10, 1), date(2096, 10, 2)
    book = openpyxl.Workbook()
    power = book.active
    power.title = "电量"
    power.append(["日期", "车间电表", "分摊电表"])
    power.append([first, 10, 5])
    power.append([second, 20, 6])
    chilled = book.create_sheet("冰水量")
    chilled.cell(1, 1, "日期")
    for column, label in (
        (4, "201一车间-5°"),
        (5, "201二车间-5°"),
        (12, "新北江提炼7°(夏季使用冰水、冬季使用循环水)"),
        (18, "201-2车间7°(夏季使用冰水、冬季使用循环水)"),
    ):
        chilled.cell(1, column, label)
    for row, day in enumerate((first, second), 2):
        chilled.cell(row, 1, day)
        for column, formula in ((4, "=900"), (5, "=800"), (12, "=90"), (18, "=25")):
            chilled.cell(row, column, formula)
    for sheet in (*SOURCE_CATEGORIES, *USAGE_SHEETS, *WORKSHOP_SHEETS, "日用量"):
        if sheet not in book:
            book.create_sheet(sheet).append(["日期", "字段"])
    book["日用量"].append([first, "=电量!B2"])
    for name, bad_formula in (
        ("201-1车间", "=冰水量!D3"),
        ("201-2车间", "=冰水量!E3"),
    ):
        target = book[name]
        target.cell(1, 3, "电")
        target.cell(1, 6, "7°冷水")
        target.cell(3, 1, second)
        target.cell(3, 3, "=电量!B2+电量!C2")
        target.cell(3, 6, bad_formula)
    archive = BytesIO()
    book.save(archive)
    payload = inspect_xlsx(archive.getvalue(), 2096)
    numeric = {
        "import_mode": "numbers",
        "report_period": "2096-10",
        "periods": ["2096-10"],
        "sheets": [
            {
                "name": sheet,
                "headers": headers,
                "cells": [
                    {"date": str(second), "column": column, "value": value}
                    for column, value in cells
                ],
            }
            for sheet, headers, cells in [
                ("电量", ["日期", "车间电表", "分摊电表"], [(2, 30), (3, 6)]),
                *(
                    (name, ["日期", "", "电", "", "", "7°冷水"], [(3, 15), (6, 900)])
                    for name in ("201-1车间", "201-2车间")
                ),
            ]
        ],
    }
    if monthly_import:
        numeric["sheets"].extend(
            {
                "name": name,
                "headers": ["日期", ""],
                "cells": [{"date": str(first), "column": 2, "value": 0}],
            }
            for name in (*SOURCE_CATEGORIES, "日用量")
            if name != "电量"
        )
    for batch in (payload, numeric):
        db_session.add(
            EnergyImportBatch(
                content_hash=uuid4().hex * 2, status="imported", payload=batch
            )
        )
    await db_session.flush()
    api = FastAPI()
    api.include_router(ledger_api.router)
    api.add_exception_handler(AppException, app_exception_handler)
    api.dependency_overrides[ledger_api.ledger_service] = lambda: EnergyLedgerService(
        db_session
    )
    async with AsyncClient(
        transport=ASGITransport(app=api), base_url="http://test"
    ) as client:
        for dataset, expected, formula in (
            ("201-1车间", 900, "=冰水量!D3"),
            ("201-2车间", 800, "=冰水量!E3"),
        ):
            result = await client.get(
                "/reporting/workbook",
                params={"year": 2096, "month": 10, "dataset": dataset},
            )
            assert result.status_code == 200
            cells = result.json()["data"]["rows"][1]["cells"]
            if monthly_import:
                assert Decimal(cells["3"]["value"]) == 15
                assert Decimal(cells["6"]["value"]) == 900
                assert cells["3"]["provenance"]["source_kind"] == "excel"
                assert result.json()["data"]["rows"][0]["cells"]["3"]["value"] is None
            else:
                # No submitted reading for the first day referenced by B2.
                assert cells["3"]["value"] is None
                assert cells["3"]["provenance"]["sources"][0]["cell"] == "B2"
                assert Decimal(cells["6"]["value"]) == expected
                assert cells["6"]["provenance"]["formula"] == formula
            result = await client.put(
                "/input-number",
                json={
                    "dataset": dataset,
                    "date": str(second),
                    "column": 6,
                    "version": 0,
                    "value": 9,
                    "reason": "尝试覆盖计算列",
                },
            )
            assert result.status_code == 422
            assert result.json()["message"] == "车间报表计算字段请更正来源数据"
        exported = await client.get(
            "/reporting/workbook/export",
            params={"year": 2096, "month": 10, "dataset": "201-1车间"},
        )
        assert exported.status_code == 200
        exported_book = openpyxl.load_workbook(
            BytesIO(exported.content), read_only=True
        )
        try:
            assert exported_book["201-1车间"]["C3"].value == (
                15 if monthly_import else None
            )
            assert exported_book["201-1车间"]["F3"].value == 900
        finally:
            exported_book.close()
        assert numeric["sheets"][1]["cells"][1]["value"] == 900


def test_next_day_input_drives_usage_and_keeps_missing_distinct_from_zero():
    book = source_book()
    book.require_inputs({("饮用水码", 2)})
    assert book.cell_on("饮用水量", 2, date(2028, 2, 28)).status == "missing_reading"
    book.set_reading("饮用水码", 2, date(2028, 2, 29), Decimal(130), version=1)
    assert book.cell_on("饮用水量", 2, date(2028, 2, 28)).value == 30
    book.set_reading("饮用水码", 2, date(2028, 2, 29), Decimal(140), version=2)
    assert book.cell_on("饮用水量", 2, date(2028, 2, 28)).value == 40
    assert book.cell_on("饮用水码", 2, date(2028, 2, 29)).provenance["version"] == 2


def test_required_non_numeric_input_cannot_be_ignored_by_sum():
    book = source_book(True)
    book.sheets["电量"].grid[2].extend(["待核对", 5])
    book.require_inputs({("电量", 3), ("电量", 4)})
    assert book.cell_on("电量", 2, date(2028, 2, 28)).status == "pending_review"


@pytest.mark.parametrize(
    "formula, expected",
    [
        ("=电量!C2:C3", 8),
        ("=@电量!C2:C3", 8),
        ("=电量!B2:D2", 3),
        ("=电量!C2:C2", 1),
        ("=SUM(电量!C2:C3)", 9),
        ("=电量!C4:C5", None),
        ("=电量!C2:D3", None),
    ],
)
def test_scalar_ranges_keep_excel_implicit_intersection(formula, expected):
    book = source_book(True)
    book.sheets["电量"].grid[2] = [None, formula, 8, 5]
    result = book.result("电量", "B3")
    assert result.value == expected
    assert result.status == (
        "complete" if expected is not None else "source_formula_error"
    )


def test_electricity_formula_is_read_only_and_new_day_copies_formula_not_values():
    book = source_book(True)
    book.require_inputs({("电量", 3), ("电量", 4)})
    assert book.cell_on("日总量", 2, date(2028, 2, 27)).value == 3
    assert book.cell_on("电量", 2, date(2028, 2, 28)).status == "missing_reading"
    book.set_reading("电量", 3, date(2028, 2, 29), Decimal(0), version=1)
    assert book.cell_on("电量", 2, date(2028, 2, 29)).status == "missing_reading"
    book.set_reading("电量", 4, date(2028, 2, 29), Decimal(5), version=1)
    assert book.cell_on("电量", 2, date(2028, 2, 29)).value == 5
    assert (
        book.cell_on("电量", 2, date(2028, 2, 29)).provenance["formula"]
        == "=SUM(C4:D4)"
    )
    with pytest.raises(ValueError, match="公式列"):
        book.set_reading("电量", 2, date(2028, 2, 29), Decimal(99), version=1)


@pytest.mark.asyncio
async def test_daily_report_calculates_workbook_with_submitted_inputs(monkeypatch):
    book = openpyxl.Workbook()
    book.remove(book.active)
    first, second, third = (date(2028, 2, day) for day in (1, 2, 3))
    for name in (*SOURCE_CATEGORIES, *USAGE_SHEETS, "日用量", *WORKSHOP_SHEETS):
        book.create_sheet(name).append(["日期", "主表"])
    raw = book["饮用水码"]
    raw.append([first, 100])
    raw.append([second, 130])
    raw.append([third, 600])
    power = book["电量"]
    power.append([first, 50])
    power.append([second, 0])
    usage = book["饮用水量"]
    usage.append([first, "=饮用水码!B3-饮用水码!B2"])
    usage.append([second, "=饮用水码!B4-饮用水码!B3"])
    usage.append([third, 999])
    daily = book["日用量"]
    daily["F1"], daily["G1"] = "电日用量", "饮用水日总量"
    for row, day in enumerate((first, second, third), 2):
        daily[f"A{row}"] = day
        daily[f"F{row}"] = f"=电量!B{row}"
        daily[f"G{row}"] = f"=饮用水量!B{row}"
    workshop = book["101车间"]
    workshop["B1"], workshop["C1"], workshop["D1"] = "饮用水", "电", "次日饮用水"
    workshop.append([first, "=饮用水量!B2/2", "=电量!B3", "=饮用水量!B3/2"])
    workshop.append([second, "=饮用水量!B3/2", "=电量!B3"])
    output = BytesIO()
    book.save(output)
    now = datetime.now(UTC)
    batch = EnergyImportBatch(
        id=uuid4(),
        created_at=now,
        status="imported",
        payload=inspect_xlsx(output.getvalue(), 2028),
    )
    meters = [
        MeterResponse(
            id=uuid4(),
            version=1,
            definition=MeterDefinition(
                code=category,
                name="主表",
                category=category,
                unit=unit,
                area="测试",
                source_sheet=sheet,
                source_column=2,
                reading_type=reading_type,
                active_from=first,
                enabled=True,
            ),
        )
        for sheet, category, unit, reading_type in (
            ("饮用水码", "drinking_water", "m³", "counter"),
            ("电量", "electricity", "kWh", "direct"),
        )
    ]
    readings = [
        EnergyReading(
            id=uuid4(),
            point_id=meter.id,
            reading_date=day,
            version=2,
            value=Decimal(value),
            source="manual",
            submitted_at=now - timedelta(hours=1),
            exception={},
        )
        for meter, day, value in (
            (meters[0], first, 100),
            (meters[0], second, 140),
            (meters[1], first, 50),
            (meters[1], second, 0),
        )
    ]
    db = AsyncMock()
    overrides: list[EnergyWorkbookEdit] = []

    async def scalars(statement):
        model = statement.column_descriptions[0]["entity"]
        # Only the archived source query matches this non-numeric batch.
        if model is EnergyImportBatch and any(
            isinstance(value, dict) and value.get("import_mode") == "numbers"
            for value in statement.compile().params.values()
        ):
            return Mock(all=Mock(return_value=[]))
        return Mock(
            all=Mock(
                return_value={
                    EnergyImportBatch: [batch],
                    EnergyReading: readings,
                    EnergyWorkbookEdit: overrides,
                }[model]
            )
        )

    db.scalars.side_effect = scalars
    counts = len(readings), len(readings)
    db.execute.return_value = Mock(
        all=Mock(return_value=[]), one=Mock(return_value=counts)
    )
    api = FastAPI()
    api.include_router(ledger_api.router)
    api.add_exception_handler(AppException, app_exception_handler)

    def get_service():
        service = EnergyLedgerService(db)
        monkeypatch.setattr(service, "meters", AsyncMock(return_value=meters))
        monkeypatch.setattr(service, "rules", AsyncMock(return_value=[]))
        monkeypatch.setattr(service, "usage_reviews", AsyncMock(return_value=[]))
        return service

    api.dependency_overrides[ledger_api.ledger_service] = get_service
    async with AsyncClient(
        transport=ASGITransport(app=api), base_url="http://test"
    ) as client:
        catalog = (
            await client.get("/reporting/datasets", params={"year": 2028, "month": 2})
        ).json()["data"]
        kinds = {item["name"]: item["kind"] for item in catalog}
        assert len(kinds) == len(catalog) == 21
        assert kinds["饮用水码"] == "reading"
        assert kinds["电量"] == "mixed"
        assert kinds["饮用水量"] == kinds["日用量"] == kinds["101车间"] == "usage"

        async def report(dataset):
            response = await client.get(
                "/reporting/workbook",
                params={
                    "year": 2028,
                    "month": 2,
                    "dataset": dataset,
                },
            )
            assert response.status_code == 200, response.text
            return response.json()["data"]

        result = await report("日用量")
        windows = [
            query.compile().params
            for call in db.scalars.call_args_list
            if (query := call.args[0]).column_descriptions[0]["entity"] is EnergyReading
            and "submitted_at IS NOT NULL" in str(query)
        ]
        assert windows and all(
            (params["reading_date_1"], params["reading_date_2"])
            == (date(2028, 2, 1), date(2028, 3, 1))
            for params in windows
        )
        first_cells, second_cells, third_cells = (
            row["cells"] for row in result["rows"][:3]
        )
        assert Decimal(first_cells["7"]["value"]) == 40
        assert Decimal(first_cells["6"]["value"]) == 50
        assert second_cells["6"]["status"] == "complete"
        assert Decimal(second_cells["6"]["value"]) == 0
        assert second_cells["7"]["status"] == "missing_dependency"
        assert second_cells["7"]["value"] is None
        assert third_cells["7"]["status"] == "pending_review"
        assert third_cells["7"]["value"] is None
        assert first_cells["7"]["provenance"]["source_batch_id"] == str(batch.id)
        assert (await report("日总量"))["rows"] == result["rows"]

        overview = await EnergyWorkbookService(get_service()).monthly_summary(
            2028, 2, "日用量", column_key="6"
        )
        electricity = overview.columns[0]
        assert electricity.subtotal == Decimal(first_cells["6"]["value"])
        assert electricity.available_days == 2
        assert electricity.expected_days == 29
        assert electricity.status == "partial"

        work = (await report("101车间"))["rows"][0]["cells"]
        assert Decimal(work["2"]["value"]) == 20
        assert Decimal(work["3"]["value"]) == 0
        assert work["3"]["provenance"]["sources"][0]["cell"] == "B3"

        assert work["4"]["value"] is None
        assert work["4"]["status"] == "missing_dependency"
        readings[1].value = Decimal(150)
        assert (
            Decimal((await report("101车间"))["rows"][0]["cells"]["2"]["value"]) == 25
        )
        assert Decimal((await report("日用量"))["rows"][0]["cells"]["7"]["value"]) == 50
        overrides.append(
            EnergyWorkbookEdit(
                dataset="饮用水码",
                period=first,
                version=1,
                definition={
                    "name": "饮用水码",
                    "cells": {"B3": {"kind": "number", "content": "180"}},
                },
            )
        )
        assert Decimal((await report("日用量"))["rows"][0]["cells"]["7"]["value"]) == 80
        assert (
            Decimal((await report("101车间"))["rows"][0]["cells"]["2"]["value"]) == 40
        )
        assert readings[1].value == 150
        invalid = await client.get(
            "/reporting/workbook",
            params={
                "year": 2028,
                "month": 2,
                "dataset": "不存在",
            },
        )
        assert invalid.status_code == 404
    db.add.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("with_snapshot", [False, True])
async def test_six_input_tables_and_live_updates_drive_derived_tables(
    db_session, monkeypatch, with_snapshot
):
    actor = User(
        id=uuid4(),
        username="schema-" + uuid4().hex,
        name="字段回归",
        role="admin",
        status="active",
        auth_source="local",
    )
    db_session.add(actor)
    await db_session.flush()
    service = EnergyLedgerService(db_session, actor)
    monkeypatch.setattr(
        ledger_notifications, "enqueue_reading_notification", AsyncMock()
    )
    meters = {}
    for sheet, category in SOURCE_CATEGORIES.items():
        definition = MeterDefinition(
            code="field_" + uuid4().hex,
            name="原始字段",
            category=category,
            unit="测试单位",
            area="测试",
            source_sheet=sheet,
            source_column=2,
            reading_type="direct" if sheet == "电量" else "counter",
            active_from=date(2028, 1, 1),
            enabled=True,
        )
        meters[sheet] = await seed_meter(service, MeterWrite(definition=definition))
        assert [item.id for item in await source_fields(service, sheet)] == [
            meters[sheet].id
        ]
    computed = await seed_meter(
        service,
        MeterWrite.model_construct(
            definition=meters["电量"].definition.model_copy(
                update={
                    "code": "computed_" + uuid4().hex,
                    "name": "总计",
                    "source_column": 3,
                }
            )
        ),
    )
    assert computed.id not in [item.id for item in await source_fields(service, "电量")]
    usage = await seed_rule(
        service,
        RuleWrite(
            definition=RuleDefinition(
                code="usage_" + uuid4().hex,
                name="饮用水量·用量",
                category="drinking_water",
                unit="测试单位",
                department="测试",
                active_from=date(2028, 1, 1),
                enabled=True,
                source_sheet="饮用水量",
                source_column=2,
                terms=[
                    RuleTerm(metric_key="point:" + meters["饮用水码"].definition.code)
                ],
            )
        ),
    )
    await seed_rule(
        service,
        RuleWrite(
            definition=RuleDefinition(
                code="daily_" + uuid4().hex,
                name="日总量·饮用水日总量",
                category="drinking_water",
                unit="测试单位",
                department="测试",
                active_from=date(2028, 1, 1),
                enabled=True,
                source_sheet="日总量",
                source_column=7,
                terms=[RuleTerm(metric_key="rule:" + usage.definition.code)],
            )
        ),
    )
    if with_snapshot:
        template = openpyxl.Workbook()
        raw = template.active
        raw.title = "饮用水码"
        raw.append(["日期", "原始字段"])
        raw.append([date(2028, 2, 27), 90])
        raw.append([date(2028, 2, 28), 100])
        derived = template.create_sheet("饮用水量")
        derived.append(["日期", "用量"])
        derived.append([date(2028, 2, 27), "=饮用水码!B3-饮用水码!B2"])
        derived.append([date(2028, 2, 28), None])
        daily = template.create_sheet("日用量")
        daily.append(["日期", None, None, None, None, None, "饮用水日总量"])
        daily.append([date(2028, 2, 27)])
        daily.append([date(2028, 2, 28)])
        data = BytesIO()
        template.save(data)
        db_session.add(
            EnergyImportBatch(
                id=uuid4(),
                content_hash=uuid4().hex * 2,
                status="imported",
                payload=inspect_xlsx(data.getvalue(), 2028),
                created_at=datetime.now(UTC) - timedelta(days=1),
            )
        )
        await db_session.flush()
    api = FastAPI()
    api.include_router(ledger_api.router)
    api.add_exception_handler(AppException, app_exception_handler)
    api.dependency_overrides[ledger_api.ledger_service] = lambda: service
    async with AsyncClient(
        transport=ASGITransport(app=api), base_url="http://test"
    ) as client:
        for day, value, version, draft in [
            ("2028-02-28", "100", 0, False),
            ("2028-03-01", "150", 0, False),
            ("2028-02-29", "130", 0, False),
            ("2028-02-29", "140", 1, True),
        ]:
            response = await client.put(
                "/input-readings",
                json={
                    "dataset": "饮用水码",
                    "reading_date": day,
                    "values": [
                        {
                            "point_id": str(meters["饮用水码"].id),
                            "value": value,
                            "version": version,
                        }
                    ],
                    "draft": draft,
                    "reason": "字段回归",
                },
            )
            assert response.status_code == 200, response.text
        report = await client.get(
            "/reporting/workbook",
            params={"year": 2028, "month": 2, "dataset": "日总量"},
        )
        assert report.status_code == 200
        assert Decimal(report.json()["data"]["rows"][27]["cells"]["7"]["value"]) == 30
        response = await client.put(
            "/input-readings",
            json={
                "dataset": "饮用水码",
                "reading_date": "2028-02-29",
                "values": [
                    {
                        "point_id": str(meters["饮用水码"].id),
                        "value": "140",
                        "version": 2,
                    }
                ],
                "draft": False,
                "reason": "字段更正",
            },
        )
        assert response.status_code == 200
        report = await client.get(
            "/reporting/workbook",
            params={"year": 2028, "month": 2, "dataset": "日总量"},
        )
        assert Decimal(report.json()["data"]["rows"][27]["cells"]["7"]["value"]) == 40
        assert Decimal(report.json()["data"]["rows"][28]["cells"]["7"]["value"]) == 10
        for dataset, field, status in [
            ("饮用水量", meters["饮用水码"], 422),
            ("电量", computed, 403),
        ]:
            response = await client.put(
                "/input-readings",
                json={
                    "dataset": dataset,
                    "reading_date": "2028-02-29",
                    "values": [
                        {"point_id": str(field.id), "value": "999", "version": 0}
                    ],
                    "draft": False,
                },
            )
            assert response.status_code == status
    assert "baseline" not in {
        item["name"]
        for item in api.openapi()["paths"]["/reporting/workbook"]["get"]["parameters"]
    }
