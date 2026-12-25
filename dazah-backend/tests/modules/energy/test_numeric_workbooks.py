"""Exercise numeric Excel import, report, export and correction through the API."""

from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
from unittest.mock import AsyncMock, Mock
from uuid import UUID
from zipfile import ZipFile

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from openpyxl import Workbook, load_workbook
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.main import app_exception_handler
from app.modules.energy import entry_card_schedule, ledger_api
from app.modules.energy.ledger_imports import IMPORT_POLICY_VERSION
from app.modules.energy.ledger_models import (
    EnergyImportBatch,
    EnergyLedgerRevision,
    EnergyReading,
    EnergyWorkbookEdit,
)
from app.modules.energy.ledger_schemas import (
    MeterDefinition,
    MeterResponse,
    WorkbookReport,
)
from app.modules.energy.ledger_service import EnergyLedgerService
from app.modules.energy.ledger_source_policy import SOURCE_CATEGORIES
from app.modules.energy.ledger_workbook import EnergyWorkbookService
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.schemas import EffectivePageGrantOut, PageDataScopeInput

BASE = "/api/v1/energy"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def workbook_bytes(
    *,
    first: int = 1,
    duplicate: bool = False,
    empty_duplicate: bool = False,
    column_label: str = "开发验证 · 数据",
) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = "车间原始数据"
    sheet.append(["日期", column_label, column_label, None, "备注", "无缓存"])
    sheet.append(
        ["10月1日", first, -2.75, "=B2-C2", "核对记录", "=1+2", "=-2.75", "=0"]
    )
    sheet.append(["10月1日" if duplicate else "10/2", None, 4, 0])
    if empty_duplicate:
        sheet.insert_rows(2)
        sheet["A2"] = "10/1"
        sheet.append(["10/1", "备注", "复核"])
    sheet.append(["2026-11-01", 5])
    other = workbook.create_sheet("日用量")
    other.append(["日期", "蒸汽日产气量"])
    other.append([None, "锅炉产气量"])
    other.append(["10/1", 2])
    output = BytesIO()
    workbook.save(output)
    cached = BytesIO()
    with ZipFile(output) as source, ZipFile(cached, "w") as destination:
        for item in source.infolist():
            content = source.read(item)
            if item.filename == "xl/worksheets/sheet1.xml":
                content = (
                    content.replace(
                        b"<f>B2-C2</f><v></v>",
                        f"<f>B2-C2</f><v>{first + 2.75}</v>".encode(),
                    )
                    .replace(b"<f>-2.75</f><v></v>", b"<f>-2.75</f><v>-2.75</v>")
                    .replace(b"<f>0</f><v></v>", b"<f>0</f><v>0</v>")
                )
            destination.writestr(item, content)
    return cached.getvalue()


def monthly_workbook_bytes(
    month: int, first: int, *, absent_days: tuple[int, ...] = ()
) -> bytes:
    workbook = Workbook()
    steam = workbook.active
    assert steam is not None
    steam.title = "蒸汽码"
    steam.append(["日期", "101车间"])
    start = date(2026, month - 1, 27)
    last = date(2026, month + 1, 1)
    for offset in range((last - start).days + 1):
        day = start + timedelta(days=offset)
        if day.month != month or day.day not in absent_days:
            steam.append([day, first])
    for name in (*SOURCE_CATEGORIES, "日用量"):
        if name != steam.title:
            sheet = workbook.create_sheet(name)
            sheet.append(["日期"])
            sheet.append([date(2026, month, 1), first])
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


@pytest.fixture
def api_state():
    batches: list[EnergyImportBatch] = []
    revisions: list[EnergyLedgerRevision] = []
    edits: list[EnergyWorkbookEdit] = []
    db = AsyncMock(spec=AsyncSession)

    def add(item):
        if isinstance(item, EnergyImportBatch):
            batches.append(item)
        elif isinstance(item, EnergyWorkbookEdit):
            edits.append(item)
        elif isinstance(item, EnergyLedgerRevision):
            revisions.append(item)
        else:
            pytest.fail(f"Unexpected record type: {type(item)}")

    async def scalar(statement):
        digest = statement.compile().params["content_hash_1"]
        return next((batch for batch in batches if batch.content_hash == digest), None)

    async def scalars(statement):
        if statement.column_descriptions[0]["entity"] is EnergyWorkbookEdit:
            return Mock(all=Mock(return_value=edits))
        if statement.column_descriptions[0]["entity"] is EnergyReading:
            return Mock(all=Mock(return_value=[]))
        assert statement.column_descriptions[0]["entity"] is EnergyImportBatch
        params = statement.compile().params
        payload = next(value for value in params.values() if isinstance(value, dict))
        period = payload["periods"][0]
        matches = [
            batch
            for batch in batches
            if batch.status == "imported" and period in batch.payload["periods"]
        ]
        return Mock(all=Mock(return_value=matches))

    async def get(model, batch_id):
        assert model is EnergyImportBatch
        return next((batch for batch in batches if batch.id == batch_id), None)

    async def execute(statement):
        import json

        if not getattr(statement, "is_select", False):
            return Mock()
        result = await scalars(statement)
        rows = [(row.id, json.dumps(row.payload)) for row in result.all()]
        return Mock(all=Mock(return_value=rows))

    db.execute.side_effect = execute
    db.add.side_effect = add
    db.scalar.side_effect = scalar
    db.scalars.side_effect = scalars
    db.get.side_effect = get
    actor = Mock(id=UUID(int=1), role="admin")
    service = EnergyLedgerService(db, actor)
    service.meters = AsyncMock(return_value=[])
    service.rules = AsyncMock(return_value=[])
    service.usage_reviews = AsyncMock(return_value=[])
    service.monthly_source = AsyncMock(return_value=None)
    app = FastAPI()
    app.include_router(ledger_api.router, prefix=BASE)
    app.add_exception_handler(AppException, app_exception_handler)
    app.dependency_overrides[ledger_api.ledger_service] = lambda: service
    return app, batches, revisions, actor


async def preview(client: AsyncClient, content: bytes, **params):
    return await client.post(
        f"{BASE}/imports/preview",
        params={"year": 2026, **params},
        files={"file": ("energy.xlsx", content, XLSX)},
    )


@pytest.mark.asyncio
async def test_default_monthly_fields_and_data_only_import(api_state):
    app, batches, revisions, _ = api_state
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        url = f"{BASE}/reporting/workbook"
        params = {"year": 2026, "month": 11, "dataset": "日用量"}
        response = await client.get(url, params=params)
        assert response.status_code == 200
        empty = WorkbookReport.model_validate(response.json()["data"])
        assert [field.key for field in empty.columns] == [str(i) for i in range(2, 11)]
        assert [field.label for field in empty.columns[1:5]] == [
            "外供用量",
            "合计",
            "外供蒸汽占比",
            "电日用量",
        ]
        assert empty.expected_count == 270 and empty.available_count == 0
        assert all(
            cell.value is None for row in empty.rows for cell in row.cells.values()
        )
        assert all(
            cell.status == "source_blank"
            for row in empty.rows
            for cell in row.cells.values()
        )
        exported = await client.get(f"{url}/export", params=params)
        assert exported.status_code == 200
        template = load_workbook(BytesIO(exported.content))
        assert [cell.value for cell in template.active[1]] == [
            "日期",
            *(column.label for column in empty.columns),
        ]
        assert template.active["A2"].value.date() == date(2026, 11, 1)
        template.close()
        assert not batches and not revisions

        book = Workbook()
        sheet = book.active
        sheet.title = "日总量"
        sheet.append(["11/2", None, 0, 42])
        stream = BytesIO()
        book.save(stream)
        result = await preview(client, stream.getvalue())
        assert result.status_code == 200
        confirmed = await client.post(
            f"{BASE}/imports/{batches[-1].id}/confirm", json={"reason": "补录"}
        )
        assert confirmed.status_code == 200
        response = await client.get(url, params=params)
        assert response.status_code == 200
        filled = WorkbookReport.model_validate(response.json()["data"])
        assert filled.columns == empty.columns
        assert filled.available_count == 2 and filled.expected_count == 270
        assert filled.rows[1].cells["3"].value == 0
        assert filled.rows[1].cells["4"].value == 42
        assert filled.rows[1].cells["5"].value is None
        directory = await client.get(f"{BASE}/reporting/datasets", params=params)
        assert len(directory.json()["data"]) == 21

        sheet.insert_rows(1)
        sheet["C1"] = "电日用量"
        stream = BytesIO()
        book.save(stream)
        assert (await preview(client, stream.getvalue())).status_code == 200
        rejected = await client.post(
            f"{BASE}/imports/{batches[-1].id}/confirm", json={"reason": "错列"}
        )
        assert rejected.status_code == 409
        assert "C 列" in rejected.json()["message"]
        assert batches[-1].status == "preview" and len(revisions) == 1


@pytest.mark.asyncio
async def test_all_default_sheets_keep_original_coordinates(api_state):
    app, _, _, _ = api_state
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        params = {"year": 2028, "month": 2}
        directory = await client.get(f"{BASE}/reporting/datasets", params=params)
        assert directory.status_code == 200
        assert len(directory.json()["data"]) == 21
        for dataset in directory.json()["data"]:
            name = dataset["name"]
            response = await client.get(
                f"{BASE}/reporting/workbook", params={**params, "dataset": name}
            )
            assert response.status_code == 200
            report = WorkbookReport.model_validate(response.json()["data"])
            fields = {field.key: field.label for field in report.columns}
            assert fields and len(report.rows) == 29
            assert report.expected_count == len(fields) * 29
            assert all(row.cells.keys() == fields.keys() for row in report.rows)
            if name == "饮用水码":
                assert fields["3"] == fields["4"] == "103-2车间"
            if name == "饮用水量":
                assert fields["6"] == "F列" and fields["7"] == "203-1车间"
            if name == "电量":
                assert len(fields) == 44 and fields["45"] == "东动力总"


@pytest.mark.asyncio
async def test_import_numbers_and_export_without_configuring_fields(api_state):
    app, batches, revisions, _ = api_state
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        data = workbook_bytes()
        result = await preview(client, data)
        assert result.status_code == 200
        batch = result.json()["data"]
        assert batch["payload"]["number_count"] == 9
        assert batch["payload"]["periods"] == ["2026-10", "2026-11"]
        assert (
            "车间原始数据!F2 公式没有可读取的数值结果" in batch["payload"]["warnings"]
        )
        assert batch["status"] == "preview"
        endpoint = f"{BASE}/imports/{batch['id']}/confirm"
        denied = await client.post(endpoint, json={"reason": " "})
        assert denied.status_code == 422
        reason = {"reason": "原表核对"}
        confirmed = await client.post(endpoint, json=reason)
        assert confirmed.status_code == 200
        assert confirmed.json()["data"]["payload"]["imported_count"] == 9
        repeated = await client.post(endpoint, json=reason)
        assert repeated.json() == confirmed.json()
        assert len(batches) == len(revisions) == 1
        assert revisions[0].reason == "原表核对"

        periods = {"year": 2026, "month": 10}
        directory = await client.get(f"{BASE}/reporting/datasets", params=periods)
        names = [sheet["name"] for sheet in directory.json()["data"]]
        assert len(names) == 22
        assert names.count("日用量") == 1
        assert "车间原始数据" in names and "蒸汽码" in names
        params = {**periods, "dataset": "车间原始数据"}
        response = await client.get(f"{BASE}/reporting/workbook", params=params)
        assert response.status_code == 200
        report = WorkbookReport.model_validate(response.json()["data"])
        assert report.numbers_only
        assert [column.label for column in report.columns[:3]] == [
            "数据",
            "数据",
            "D列",
        ]
        assert [column.key for column in report.columns[:3]] == ["2", "3", "4"]
        assert all(column.unit == "" for column in report.columns)
        assert report.rows[0].cells["2"].value == 1
        assert report.rows[0].cells["3"].value == Decimal("-2.75")
        assert report.rows[0].cells["4"].value == Decimal("3.75")
        assert report.rows[0].cells["4"].provenance["source_kind"] == "formula"
        assert report.rows[0].cells["4"].provenance["formula"] == "=B2-C2"
        assert report.rows[0].cells["7"].value == Decimal("-2.75")
        assert report.rows[0].cells["7"].provenance["formula"] == "=-2.75"
        assert report.rows[0].cells["8"].value == 0
        assert report.rows[1].cells["2"].value is None
        assert report.rows[1].cells["4"].value == 0
        exported = await client.get(f"{BASE}/reporting/workbook/export", params=params)
        assert exported.status_code == 200
        workbook = load_workbook(
            BytesIO(exported.content), read_only=True, data_only=True
        )
        try:
            assert workbook["车间原始数据"]["B1"].value == "数据"
            assert workbook["车间原始数据"]["C1"].value == "数据"
            assert workbook["车间原始数据"]["B2"].value == 1
            assert workbook["车间原始数据"]["D2"].value == 3.75
            assert workbook["车间原始数据"]["C2"].value == -2.75
            assert workbook["车间原始数据"]["G2"].value == -2.75
            assert workbook["车间原始数据"]["B3"].value is None
        finally:
            workbook.close()

        entry = {"dataset": "车间原始数据", "reading_date": "2026-10-01"}
        received = await client.get(f"{BASE}/input-number", params=entry)
        assert received.status_code == 200
        assert len(received.json()["data"]["rows"]) == 1
        change = {
            "dataset": "车间原始数据",
            "date": "2026-10-01",
            "column": 2,
            "version": 0,
            "value": "-0.5",
            "reason": "源表更正",
        }
        saved = await client.put(f"{BASE}/input-number", json=change)
        assert saved.status_code == 200
        assert saved.json()["data"]["provenance"]["version"] == 1
        conflict = await client.put(f"{BASE}/input-number", json=change)
        assert conflict.status_code == 409
        received = await client.get(f"{BASE}/input-number", params=entry)
        assert received.json()["data"]["rows"][0]["cells"]["2"]["value"] == "-0.5"
        assert revisions[-1].payload["before"] == "1"


@pytest.mark.asyncio
async def test_report_displays_stored_excel_negatives_without_changing_history(
    api_state,
):
    app, batches, revisions, _ = api_state
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        previewed = await preview(client, workbook_bytes())
        assert previewed.status_code == 200
        batch = batches[-1]
        batch.status = "imported"
        original = deepcopy(batch.payload)

        params = {"year": 2026, "month": 10, "dataset": "车间原始数据"}
        response = await client.get(f"{BASE}/reporting/workbook", params=params)
        assert response.status_code == 200
        report = WorkbookReport.model_validate(response.json()["data"])
        cells = report.rows[0].cells
        assert cells["7"].value == Decimal("-2.75")
        assert cells["7"].status == "complete"
        assert cells["8"].value == 0
        assert cells["4"].value == Decimal("3.75")
        assert report.available_count == 7

        exported = await client.get(f"{BASE}/reporting/workbook/export", params=params)
        assert exported.status_code == 200
        workbook = load_workbook(
            BytesIO(exported.content), read_only=True, data_only=True
        )
        try:
            sheet = workbook["车间原始数据"]
            assert sheet["G2"].value == -2.75
            assert sheet["H2"].value == 0
            assert sheet["D2"].value == 3.75
        finally:
            workbook.close()
        assert batch.payload == original
        assert not revisions


@pytest.mark.asyncio
async def test_import_filters_range_and_rejects_conflict_or_invalid_file(
    api_state, monkeypatch
):
    app, batches, revisions, actor = api_state
    reports = EffectivePageGrantOut(
        page_key="energy:reports",
        module_code="energy",
        data_scope=PageDataScopeInput(scope_type="not_applicable"),
        permissions=["access", "query", "operate"],
        source="user",
    )
    monkeypatch.setattr(
        PagePermissionService, "effective_grants", AsyncMock(return_value=[reports])
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        invalid = await preview(client, b"invalid")
        assert invalid.status_code == 422
        duplicate = await preview(client, workbook_bytes(duplicate=True))
        assert duplicate.status_code == 422
        assert "重复日期" in duplicate.json()["message"]
        actor.role = "user"
        denied = await preview(client, workbook_bytes())
        assert denied.status_code == 403
        assert not batches
        reports.sensitive_actions.append("bulk_import")
        start = {"start_date": "2026-10-01", "end_date": "2026-10-01"}
        result = await preview(client, workbook_bytes(), **start)
        assert result.status_code == 200
        original = result.json()["data"]
        assert original["payload"]["number_count"] == 6
        assert original["payload"]["periods"] == ["2026-10"]
        reason = {"reason": "原表核对"}
        done = await client.post(
            f"{BASE}/imports/{original['id']}/confirm", json=reason
        )
        assert done.status_code == 200
        result = await preview(client, workbook_bytes(first=2))
        assert result.status_code == 200
        conflict = result.json()["data"]
        blocked = await client.post(
            f"{BASE}/imports/{conflict['id']}/confirm", json=reason
        )
        assert blocked.status_code == 409
        assert "整批未导入" in blocked.json()["message"]
        assert batches[-1].status == "preview"
        assert len(revisions) == 1
        missing = await client.get(
            f"{BASE}/input-number",
            params={
                "dataset": "车间原始数据",
                "reading_date": "2026-11-01",
            },
        )
        assert missing.status_code == 200
        assert missing.json()["data"] is None


@pytest.mark.asyncio
async def test_date_only_rows_do_not_block_numeric_preview(api_state):
    app, _, _, _ = api_state
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        result = await preview(client, workbook_bytes(empty_duplicate=True))
        assert result.status_code == 200
        cells = result.json()["data"]["payload"]["sheets"][0]["cells"]
        values = [
            (cell["cell"], cell["value"]) for cell in cells if cell["column"] == 2
        ]
        assert values == [
            ("B3", "1"),
            ("B6", "5"),
        ]


@pytest.mark.asyncio
async def test_imports_numeric_text_and_iso_timestamp_dates(api_state):
    app, _, _, _ = api_state
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = "车间明细"
    sheet.append(["日期", "金额", "占比", "备注", "用量", "差额", "折算"])
    sheet.append(
        [
            "2026-10-01 08:30:00",
            " －１，２３４．５０ ",
            "１２．５％",
            "1,23",
            "10,000",
            "(234.50)",
            "2.5E-2",
        ]
    )
    sheet.append(
        [
            "2026-10-02T00:15:00+08:00",
            "−0.125",
            ".5%",
            "1²",
            "(+3)",
            "100 吨",
            "1e999",
        ]
    )
    content = BytesIO()
    workbook.save(content)

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await preview(client, content.getvalue())
        assert response.status_code == 200, response.text
        data = response.json()["data"]
        assert data["payload"]["periods"] == ["2026-10"]
        assert data["payload"]["number_count"] == 7
        assert (
            await client.post(
                f"{BASE}/imports/{data['id']}/confirm", json={"reason": "核对文本数据"}
            )
        ).status_code == 200

        report = await client.get(
            f"{BASE}/reporting/workbook",
            params={"year": 2026, "month": 10, "dataset": "车间明细"},
        )
        assert report.status_code == 200, report.text
        rows = WorkbookReport.model_validate(report.json()["data"]).rows
        assert {key: cell.value for key, cell in rows[0].cells.items()} == {
            "2": Decimal("-1234.50"),
            "3": Decimal("0.125"),
            "5": Decimal(10000),
            "6": Decimal("-234.50"),
            "7": Decimal("0.025"),
        }
        assert rows[1].cells["2"].value == Decimal("-0.125")
        assert rows[1].cells["3"].value == Decimal("0.005")
        assert rows[1].cells["5"].value is None
        assert rows[1].cells["6"].value is None
        assert rows[1].cells["7"].value is None


@pytest.mark.asyncio
async def test_reimport_matches_cleaned_headers_and_rejects_different_column_names(
    api_state,
):
    app, _, revisions, _ = api_state
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        original = await preview(client, workbook_bytes())
        assert original.status_code == 200
        path = f"{BASE}/imports/{original.json()['data']['id']}/confirm"
        assert (await client.post(path, json={"reason": "原版表头"})).status_code == 200

        cleaned = await preview(client, workbook_bytes(column_label=" 数据 "))
        assert cleaned.status_code == 200
        path = f"{BASE}/imports/{cleaned.json()['data']['id']}/confirm"
        repeated = await client.post(path, json={"reason": "验证前缀已去除"})
        assert repeated.status_code == 200, repeated.text
        assert repeated.json()["data"]["payload"]["imported_count"] == 0

        different = await preview(client, workbook_bytes(column_label="其他计量字段"))
        assert different.status_code == 200
        path = f"{BASE}/imports/{different.json()['data']['id']}/confirm"
        conflict = await client.post(path, json={"reason": "表头应拒绝覆盖"})
        assert conflict.status_code == 409
        assert "请核对 B 列的名称及顺序" in conflict.json()["message"]
        assert len(revisions) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [0, 4])
async def test_incomplete_month_imports_present_days_without_warnings(api_state, value):
    app, _, _, _ = api_state
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        content = monthly_workbook_bytes(9, value, absent_days=(2, 16, 29, 30))
        result = await preview(client, content)
        assert result.status_code == 200
        data = result.json()["data"]
        payload = data["payload"]
        assert payload["periods"] == ["2026-09"]
        assert payload["warnings"] == []
        assert payload["number_count"] == 32
        confirmed = await client.post(
            f"{BASE}/imports/{data['id']}/confirm", json={"reason": "月报数据"}
        )
        assert confirmed.status_code == 200
        assert confirmed.json()["data"]["payload"]["imported_count"] == 32
        report = await client.get(
            f"{BASE}/reporting/workbook",
            params={"year": 2026, "month": 9, "dataset": "蒸汽码"},
        )
        assert report.status_code == 200
        service = app.dependency_overrides[ledger_api.ledger_service]()
        edits = await EnergyWorkbookService(service).edits(2026, 9)
        steam = await edits.report("蒸汽码")
        assert len(steam.columns) == 33
        assert [column.key for column in edits.feishu_columns(steam)] == ["2"]
        rows = report.json()["data"]["rows"]
        assert rows[1]["cells"]["2"]["value"] is None
        assert rows[2]["cells"]["2"]["value"] == str(value)
        assert rows[29]["cells"]["2"]["value"] is None


@pytest.mark.asyncio
async def test_imports_workbook_with_only_negative_numbers(api_state):
    app, batches, revisions, _ = api_state
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        result = await preview(client, monthly_workbook_bytes(9, -1))
        assert result.status_code == 200, result.text
        endpoint = f"{BASE}/imports/{batches[-1].id}/confirm"
        response = await client.post(endpoint, json={"reason": "原表核对"})
        assert response.status_code == 200
        report = await client.get(
            f"{BASE}/reporting/workbook",
            params={"year": 2026, "month": 9, "dataset": "蒸汽码"},
        )
        assert report.json()["data"]["rows"][0]["cells"]["2"]["value"] == "-1"
        assert len(revisions) == 1


@pytest.mark.asyncio
async def test_reupload_restores_negatives_skipped_by_older_import(api_state):
    app, batches, _, _ = api_state
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        content = workbook_bytes()
        assert (await preview(client, content)).status_code == 200
        legacy = batches[-1]
        prefix = f"numbers:3:{IMPORT_POLICY_VERSION}:2026:None:None:"
        legacy.content_hash = sha256(prefix.encode() + content).hexdigest()
        legacy.status = "imported"
        sheet = legacy.payload["sheets"][0]
        sheet["cells"] = [
            entry for entry in sheet["cells"] if Decimal(entry["value"]) >= 0
        ]

        new_preview = await preview(client, content)
        assert new_preview.status_code == 200
        assert new_preview.json()["data"]["id"] != str(legacy.id)
        confirmed = await client.post(
            f"{BASE}/imports/{batches[-1].id}/confirm", json={"reason": "补齐原表负数"}
        )
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["data"]["payload"]["imported_count"] == 2


@pytest.mark.asyncio
async def test_missing_next_meter_skips_only_dependent_negatives(api_state):
    app, batches, _, _ = api_state
    book = Workbook()
    readings = book.active
    readings.title = "蒸汽码"
    readings.append(["日期", "101车间", "101采暖", "102-1车间"])
    readings.append([date(2026, 9, 29), 10, 8, 12])
    readings.append([date(2026, 9, 30), None, 0, 9])
    usage = book.create_sheet("蒸汽量")
    usage.append(["日期"])
    usage.append(
        [
            date(2026, 9, 29),
            "=('蒸汽码'!$B$3-'蒸汽码'!$B$2)*2",
            "=蒸汽码!C3-蒸汽码!C2",
            "=蒸汽码!D3-蒸汽码!D2",
            -7,
        ]
    )
    summary = book.create_sheet("日用量")
    summary.append(["日期"])
    summary.append([date(2026, 9, 29), "=蒸汽量!B2", "=蒸汽量!D2", "=B2+C2"])
    stream = BytesIO()
    book.save(stream)
    cached = BytesIO()
    with ZipFile(stream) as source, ZipFile(cached, "w") as target:
        for part in source.infolist():
            body = source.read(part)
            for value in {
                "xl/worksheets/sheet2.xml": [-20, -8, -3],
                "xl/worksheets/sheet3.xml": [-20, -3, -23],
            }.get(part.filename, []):
                body = body.replace(b"</f><v></v>", f"</f><v>{value}</v>".encode(), 1)
            target.writestr(part, body)

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        result = await preview(client, cached.getvalue())
        assert result.status_code == 200
        payload = result.json()["data"]["payload"]
        assert payload["number_count"] == 9
        assert any("次日" in warning for warning in payload["warnings"])
        batch = batches[-1]
        confirmed = await client.post(
            f"{BASE}/imports/{batch.id}/confirm", json={"reason": "核对次日抄表"}
        )
        assert confirmed.status_code == 200
        assert confirmed.json()["data"]["payload"]["imported_count"] == 9
        # The negative cache was omitted, but its original formula must
        # survive until the next reading is supplied.
        url = f"{BASE}/reporting/workbook"
        patch = dict(
            year=2026,
            month=9,
            dataset="蒸汽码",
            version=0,
            reason="补录",
            cells=[dict(day=30, column=2, input=dict(kind="number", content="15"))],
        )
        assert (await client.put(url, json=patch)).status_code == 200
        params = dict(year=2026, month=9, dataset="日用量")
        filled = await client.get(url, params=params)
        assert filled.status_code == 200
        row = WorkbookReport.model_validate(filled.json()["data"]).rows[28]
        assert row.cells["2"].value == 10
        assert row.cells["4"].value == 7
        patch.update(version=1, cells=[dict(day=30, column=2, input=None)])
        assert (await client.put(url, json=patch)).status_code == 200
        # Older batches stored the cached results even when readings were blank.
        for sheet, column, value, formula in [
            ("蒸汽量", 2, -20, "=(蒸汽码!B3-蒸汽码!B2)*2"),
            ("日用量", 2, -20, "=蒸汽量!B2"),
            ("日用量", 4, -23, "=B2+C2"),
        ]:
            original = next(s for s in batch.payload["sheets"] if s["name"] == sheet)
            original["cells"].append(
                {
                    "column": column,
                    "cell": "D2" if column == 4 else "B2",
                    "date": "2026-09-29",
                    "value": str(value),
                    "formula": formula,
                }
            )
        stored = deepcopy(batch.payload)
        url = f"{BASE}/reporting/workbook"
        params = {"year": 2026, "month": 9, "dataset": "蒸汽量"}
        result = await client.get(url, params=params)
        assert result.status_code == 200
        report = WorkbookReport.model_validate(result.json()["data"])
        cells = report.rows[28].cells
        assert report.available_count == 3
        assert cells["2"].status == "source_blank" and cells["2"].value is None
        assert [cells[k].value for k in ("3", "4", "5")] == [-8, -3, -7]
        params["dataset"] = "日用量"
        result = await client.get(url, params=params)
        assert result.status_code == 200
        summary_cells = result.json()["data"]["rows"][28]["cells"]
        assert [summary_cells[k]["value"] for k in ("2", "3", "4")] == [
            None,
            "-3",
            None,
        ]
        exported = await client.get(f"{url}/export", params=params)
        assert exported.status_code == 200
        output = load_workbook(BytesIO(exported.content))
        assert [output.active[f"{col}30"].value for col in "BCD"] == [None, -3, None]
        output.close()
        assert batch.payload == stored

        # A prior import of the same workbook saved only cached values.
        legacy = EnergyImportBatch(
            id=UUID(int=500), status="imported", payload=deepcopy(stored)
        )
        for source_sheet in legacy.payload["sheets"]:
            for entry in source_sheet["cells"]:
                entry.pop("formula", None)
        batches.insert(0, legacy)
        legacy_snapshot = deepcopy(legacy.payload)
        result = await client.get(url, params=params)
        assert result.status_code == 200
        row = result.json()["data"]["rows"][28]["cells"]
        assert [row[k]["value"] for k in ("2", "3", "4")] == [None, "-3", None]
        assert row["3"]["provenance"]["source_batch_id"] == str(legacy.id)
        assert legacy.payload == legacy_snapshot
        # An explicit next-day zero makes this a different source, even if
        # both files happen to contain the same negative delta.
        legacy.payload["sheets"][0]["cells"].append(
            {"date": "2026-09-30", "column": 2, "cell": "B3", "value": "0"}
        )
        different = await client.get(url, params=params)
        assert different.status_code == 200
        assert different.json()["data"]["rows"][28]["cells"]["2"]["value"] == "-20"


@pytest.mark.asyncio
async def test_negative_backfill_requires_same_month_and_historical_headers(api_state):
    app, batches, revisions, _ = api_state

    def source(month: int, label: str = "压缩空气", existing: int = 12) -> bytes:
        book = Workbook()
        sheet = book.active
        sheet.title = "102-1车间"
        sheet.append(["日期", "饮用水", "电", "蒸汽", label])
        sheet.append([date(2026, month, 28), None, None, None, existing])
        sheet.append([date(2026, month, 29), None, None, None, -5.75])
        stream = BytesIO()
        book.save(stream)
        return stream.getvalue()

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        content = source(9)
        assert (await preview(client, content)).status_code == 200
        legacy = batches[-1]
        prefix = f"numbers:3:{IMPORT_POLICY_VERSION}:2026:None:None:"
        legacy.content_hash = sha256(prefix.encode() + content).hexdigest()
        legacy.status = "imported"
        legacy.payload["sheets"][0]["cells"].pop()

        async def confirm(data: bytes):
            result = await preview(client, data)
            assert result.status_code == 200
            return await client.post(
                f"{BASE}/imports/{result.json()['data']['id']}/confirm",
                json={"reason": "核对历史负数"},
            )

        for invalid in (source(8), source(9, "其他"), source(9, existing=13)):
            assert (await confirm(invalid)).status_code == 409
        result = await confirm(content)
        assert result.status_code == 200
        assert result.json()["data"]["payload"]["imported_count"] == 1
        assert (await confirm(content)).json() == result.json()
        assert len(revisions) == 1
        report = await client.get(
            f"{BASE}/reporting/workbook",
            params={"year": 2026, "month": 9, "dataset": "102-1车间"},
        )
        assert report.status_code == 200
        data = report.json()["data"]
        assert data["columns"][0]["label"] == "压缩空气"
        assert data["rows"][27]["cells"]["5"]["value"] == "12"
        assert data["rows"][28]["cells"]["5"]["value"] == "-5.75"


@pytest.mark.asyncio
async def test_legacy_october_rows_do_not_populate_november(api_state):
    app, batches, _, _ = api_state
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        result = await preview(
            client, monthly_workbook_bytes(10, 0), start_date="2026-09-27"
        )
        assert result.status_code == 200
        october = batches[-1]
        october.payload.pop("report_period")
        october.payload["start_date"] = None
        october.status = "imported"
        service = app.dependency_overrides[ledger_api.ledger_service]()
        service.meters.return_value = [
            MeterResponse(
                id=UUID(int=2),
                version=1,
                definition=MeterDefinition(
                    code="steam",
                    name="蒸汽码·101车间",
                    category="steam",
                    area="101",
                    unit="t",
                    active_from=date(2026, 1, 1),
                    enabled=True,
                    source_sheet="蒸汽码",
                    source_column=2,
                ),
            )
        ]
        params = {"year": 2026, "month": 11, "dataset": "蒸汽码"}
        url = f"{BASE}/reporting/workbook"
        response = await client.get(url, params=params)
        assert response.status_code == 200
        report = WorkbookReport.model_validate(response.json()["data"])
        assert len(report.columns) == 33 and len(report.rows) == 30
        assert report.columns[0].label == "101车间"
        assert report.available_count == 0
        assert all(
            cell.value is None and cell.status == "source_blank"
            for row in report.rows
            for cell in row.cells.values()
        )
        exported = await client.get(f"{url}/export", params=params)
        assert exported.status_code == 200
        book = load_workbook(BytesIO(exported.content))
        assert book.active["B2"].value is None
        book.close()
        current = await client.get(url, params={**params, "month": 10})
        assert current.json()["data"]["rows"][0]["cells"]["2"]["value"] == "0"

        partial = await preview(client, monthly_workbook_bytes(11, 5, absent_days=(1,)))
        assert partial.status_code == 200
        confirmed = await client.post(
            f"{BASE}/imports/{batches[-1].id}/confirm", json={"reason": "十一月补录"}
        )
        assert confirmed.status_code == 200
        rows = (await client.get(url, params=params)).json()["data"]["rows"]
        assert rows[0]["cells"]["2"]["value"] is None
        assert rows[1]["cells"]["2"]["value"] == "5"


@pytest.mark.asyncio
@pytest.mark.parametrize("manual_correction", [False, True])
async def test_monthly_import_prefers_own_month_over_legacy_overlap(
    api_state, manual_correction
):
    app, batches, revisions, _ = api_state
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        result = await preview(
            client, monthly_workbook_bytes(8, 8), start_date="2026-07-27"
        )
        assert result.status_code == 200
        august = batches[-1]
        assert august.payload["periods"] == ["2026-07", "2026-08", "2026-09"]
        # Simulate an existing batch from the former unrestricted default.
        august.payload.pop("report_period", None)
        august.payload["start_date"] = None
        stale = await client.post(
            f"{BASE}/imports/{august.id}/confirm", json={"reason": "旧版预览"}
        )
        assert stale.status_code == 409
        assert "重新预览" in stale.json()["message"]
        august.status = "imported"
        params = {"dataset": "蒸汽码", "reading_date": "2026-07-29"}
        if manual_correction:
            # The manual correction predates the monthly ownership filter.
            august.payload["start_date"] = "2026-07-27"
            corrected = await client.put(
                f"{BASE}/input-number",
                json={
                    "dataset": "蒸汽码",
                    "date": "2026-07-29",
                    "column": 2,
                    "version": 0,
                    "value": "9",
                    "reason": "人工核对",
                },
            )
            assert corrected.status_code == 200
            august.payload["start_date"] = None
        result = await preview(client, monthly_workbook_bytes(7, 7))
        assert result.status_code == 200
        july = result.json()["data"]
        assert july["payload"]["periods"] == ["2026-07"]
        confirm = await client.post(
            f"{BASE}/imports/{july['id']}/confirm", json={"reason": "本月原表"}
        )
        assert confirm.status_code == (409 if manual_correction else 200)
        if manual_correction:
            assert "整批未导入" in confirm.json()["message"]
        else:
            assert confirm.json()["data"]["status"] == "imported"
            assert revisions[-1].reason == "本月原表"
        report = await client.get(f"{BASE}/input-number", params=params)
        assert report.status_code == 200
        cell = report.json()["data"]["rows"][0]["cells"]["2"]
        assert cell["value"] == ("9" if manual_correction else "7")
        assert cell["provenance"]["source_batch_id"] == (
            str(august.id) if manual_correction else july["id"]
        )


@pytest.mark.asyncio
async def test_confirmed_numbers_round_trip_with_postgres(db_session):
    from app.modules.energy.ledger_imports import confirm_import, preview_import
    from app.modules.energy.ledger_schemas import NumberImportConfirm

    service = EnergyLedgerService(db_session, Mock(id=None, role="admin"))
    previewed = await preview_import(service, workbook_bytes(), 2087, numbers_only=True)
    confirmed = await confirm_import(
        service, previewed.id, NumberImportConfirm(reason="数值导入事务测试")
    )
    assert confirmed.status == "imported"
    report = await EnergyWorkbookService(service).report(2087, 10, "车间原始数据")
    assert report.numbers_only
    assert report.available_count == 7
    assert report.rows[0].cells["3"].value == Decimal("-2.75")
    assert report.rows[0].cells["7"].value == Decimal("-2.75")
    assert report.rows[0].cells["4"].value == Decimal("3.75")
    assert report.rows[1].cells["2"].value is None


@pytest.mark.asyncio
async def test_card_fields_for_empty_month_and_date_validation(api_state, monkeypatch):
    app, _, _, _ = api_state
    monkeypatch.setattr(
        entry_card_schedule, "_settings_row", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        entry_card_schedule, "list_active_user_options", AsyncMock(return_value=[])
    )
    url = f"{BASE}/entry-card-settings"
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        invalid = await client.get(url, params={"reading_date": "2024-02-30"})
        assert invalid.status_code == 422
        response = await client.get(url, params={"reading_date": "2024-02-29"})
        assert response.status_code == 200
        fields = response.json()["data"]["field_options"]
        assert all(fields[name] for name in SOURCE_CATEGORIES)
        assert fields["饮用水码"][0]["name"] == "103-1车间"
        assert not any(item["name"] in {"合计", "总计"} for item in fields["电量"])
        service = app.dependency_overrides[ledger_api.ledger_service]()
        edits = await EnergyWorkbookService(service).edits(2024, 2)
        targets = await edits.card_fields("饮用水码", date(2024, 2, 29))
        assert targets and {col for col, _ in targets.values()} == {
            item["column"] for item in fields["饮用水码"]
        }
        result = await preview(client, monthly_workbook_bytes(9, 4))
        confirmed = await client.post(
            f"{BASE}/imports/{result.json()['data']['id']}/confirm",
            json={"reason": "月报数据"},
        )
        assert confirmed.status_code == 200
        imported = await client.get(url, params={"reading_date": "2026-09-02"})
        assert imported.status_code == 200
        assert [
            item["column"]
            for item in imported.json()["data"]["field_options"]["蒸汽码"]
        ] == [2]


def test_cached_daily_zero_requires_actual_inputs_and_preserves_manual_zero():
    from app.modules.energy.ledger_numbers import NumberMonth

    def batch(index, formulas):
        sheets = []
        for name, entries in [
            (
                "电量",
                [
                    ("C2", 3, 28, 12, None),
                    ("D2", 4, 28, 21, None),
                    ("B3", 2, 29, 0, "=C3+D3"),
                    ("B4", 2, 30, 0, "=C4+D4"),
                    ("C4", 3, 30, 0, None),
                    ("D4", 4, 30, 0, None),
                ],
            ),
            (
                "日用量",
                [
                    ("F5", 6, 29, 0, "=电量!B3"),
                    ("F6", 6, 30, 0, "=电量!B4"),
                    ("G5", 7, 29, 0, None),
                ],
            ),
        ]:
            sheets.append(
                {
                    "name": name,
                    "headers": list("ABCDEFG"),
                    "cells": [
                        dict(
                            cell=address,
                            column=col,
                            date=f"2026-09-{day}",
                            value=value,
                            formula=formula if formulas else None,
                        )
                        for address, col, day, value, formula in entries
                    ],
                }
            )
        return EnergyImportBatch(
            id=UUID(int=index), payload={"sheets": sheets, "report_period": "2026-09"}
        )

    legacy, original = batch(1, False), batch(2, True)
    assert NumberMonth(2026, 9, [legacy]).report("日用量").available_count == 3
    report = NumberMonth(2026, 9, [legacy, original]).report("日用量")
    assert report.available_count == 2
    assert report.rows[28].cells["6"].status == "missing_dependency"
    assert report.rows[28].cells["6"].value is None
    assert report.rows[28].cells["7"].value == report.rows[29].cells["6"].value == 0
    original.payload["number_edits"] = [
        dict(sheet="日用量", date="2026-09-29", column=6, value=0, version=1)
    ]
    assert (
        NumberMonth(2026, 9, [legacy, original]).report("日用量").available_count == 3
    )


@pytest.mark.asyncio
async def test_excel_links_follow_original_rows_and_both_edit_paths(api_state):
    app, batches, _, _ = api_state

    def item(day, column, value, cell, formula=None):
        return dict(
            date=f"2026-10-{day:02}",
            column=column,
            value=value,
            cell=cell,
            formula=formula,
        )

    batches.append(
        EnergyImportBatch(
            id=UUID(int=123),
            status="imported",
            payload={
                "periods": ["2026-10"],
                "import_mode": "numbers",
                "sheets": [
                    dict(
                        name="电量",
                        headers=["日期", "总计", "甲", "乙", "丙"],
                        cells=[
                            item(1, 2, 60, "B6", "=SUM(C6:E6)"),
                            item(1, 3, 10, "C6"),
                            item(1, 4, 20, "D6"),
                            item(1, 5, 30, "E6"),
                            item(2, 4, 300, "D7"),
                        ],
                    ),
                    dict(
                        name="日用量",
                        headers=["日期", "用电"],
                        cells=[item(1, 2, 60, "B7", "=电量!B6")],
                    ),
                    dict(
                        name="101车间",
                        headers=["日期", "用电"],
                        cells=[item(2, 2, 20, "B7", "=电量!D6"), item(1, 2, 888, "B6")],
                    ),
                ],
            },
        )
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        url = f"{BASE}/reporting/workbook"
        period = dict(year=2026, month=10)

        async def read(name, day=1):
            response = await client.get(url, params=dict(**period, dataset=name))
            assert response.status_code == 200
            return (
                WorkbookReport.model_validate(response.json()["data"])
                .rows[day - 1]
                .cells["2"]
            )

        change = dict(
            dataset="电量",
            column=4,
            date="2026-10-01",
            value=40,
            version=0,
            reason="核对",
        )
        assert (
            await client.put(f"{BASE}/input-number", json=change)
        ).status_code == 200
        assert (await read("日用量")).value == 80
        assert (await read("101车间", 2)).value == 40
        patch = dict(
            **period,
            dataset="电量",
            version=0,
            reason="核对",
            cells=[dict(day=1, column=4, input=dict(kind="number", content="0"))],
        )
        saved = await client.put(url, json=patch)
        assert saved.status_code == 200
        assert (
            WorkbookReport.model_validate(saved.json()["data"]).rows[0].cells["2"].value
            == 40
        )
        assert (await read("日用量")).value == 40
        assert (await read("101车间", 2)).value == 0
        assert (await read("101车间")).value == 888
        assert (await client.put(url, json=patch)).status_code == 409
        patch.update(version=1, cells=[dict(day=1, column=4, input=None)])
        assert (await client.put(url, json=patch)).status_code == 200
        assert (await read("日用量")).value == 80

        exported = await client.get(
            f"{url}/export", params=dict(**period, dataset="日用量")
        )
        assert exported.status_code == 200
        book = load_workbook(BytesIO(exported.content), data_only=True)
        assert book.active["B2"].value == 80
        book.close()
        patch.update(version=2, cells=[dict(day=1, column=4, input=dict(kind="blank"))])
        assert (await client.put(url, json=patch)).status_code == 200
        assert (await read("101车间", 2)).status == "missing_dependency"
        assert (await read("日用量")).value is None
