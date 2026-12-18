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
from app.modules.energy import ledger_api
from app.modules.energy.ledger_imports import IMPORT_POLICY_VERSION
from app.modules.energy.ledger_models import (
    EnergyImportBatch,
    EnergyLedgerRevision,
    EnergyWorkbookEdit,
)
from app.modules.energy.ledger_schemas import WorkbookReport
from app.modules.energy.ledger_service import EnergyLedgerService
from app.modules.energy.ledger_source_policy import SOURCE_CATEGORIES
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
    steam.append(["日期", "表码"])
    start = date(2026, month - 1, 27)
    last = date(2026, month + 1, 1)
    for offset in range((last - start).days + 1):
        day = start + timedelta(days=offset)
        if day.month != month or day.day not in absent_days:
            steam.append([day, first])
    for name in (*SOURCE_CATEGORIES, "日用量"):
        if name != steam.title:
            sheet = workbook.create_sheet(name)
            sheet.append(["日期", "数值"])
            sheet.append([date(2026, month, 1), first])
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


@pytest.fixture
def api_state():
    batches: list[EnergyImportBatch] = []
    revisions: list[EnergyLedgerRevision] = []
    db = AsyncMock(spec=AsyncSession)

    def add(item):
        if isinstance(item, EnergyImportBatch):
            batches.append(item)
        elif isinstance(item, EnergyLedgerRevision):
            revisions.append(item)
        else:
            pytest.fail(f"Unexpected record type: {type(item)}")

    async def scalar(statement):
        digest = statement.compile().params["content_hash_1"]
        return next((batch for batch in batches if batch.content_hash == digest), None)

    async def scalars(statement):
        if statement.column_descriptions[0]["entity"] is EnergyWorkbookEdit:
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

    db.add.side_effect = add
    db.scalar.side_effect = scalar
    db.scalars.side_effect = scalars
    db.get.side_effect = get
    actor = Mock(id=UUID(int=1), role="admin")
    service = EnergyLedgerService(db, actor)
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
        assert [sheet["name"] for sheet in directory.json()["data"]] == [
            "车间原始数据",
            "日用量",
        ]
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
    from app.modules.energy.ledger_workbook import EnergyWorkbookService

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
