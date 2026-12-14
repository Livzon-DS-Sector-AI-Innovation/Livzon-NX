from dataclasses import replace
from re import fullmatch
from unittest.mock import AsyncMock
from uuid import uuid4

from httpx import ASGITransport, AsyncClient, AsyncHTTPTransport, Request, Response
from pytest import MonkeyPatch
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.production import fa450_feishu
from app.modules.production import fermentation_board_api as fermentation
from app.modules.production.api import router
from app.modules.production.lv_workbook import LV_WORKBOOK
from tests.modules.production.test_page_permission_acceptance import acceptance_app

_PATH = "/api/v1/production/lv/fermentation/source"
_HEADER = {"X-Dazah-Page-Key": "production:overview"}


async def test_lv_sync_expands_summary_snapshot_with_all_business_sheets(
    monkeypatch: MonkeyPatch,
    db_session: AsyncSession,
) -> None:
    monkeypatch.setattr(
        fermentation,
        "LV_WORKBOOK",
        replace(LV_WORKBOOK, setting_key=f"lv_test_{uuid4().hex}"),
    )
    monkeypatch.setattr(fa450_feishu, "encrypt_secret", lambda _: "test-only-encrypted")
    monkeypatch.setattr(fa450_feishu, "decrypt_secret", lambda _: "test-only-secret")
    columns = {fa450_feishu._column(i): i for i in range(57)}
    rows: list[list[object]] = [[None] * 57 for _ in range(4)]
    for name, index, value in (
        ("A", 1, "批号"),
        ("V", 2, "罐号"),
        ("W", 2, "进罐日期"),
        ("AR", 2, "放罐日期"),
        ("BB", 3, "总产量"),
    ):
        rows[index][columns[name]] = value
    for number in ("LV-99701", "MV-99702"):
        row: list[object] = [None] * 57
        for name, value in (
            ("A", number),
            ("V", "301B"),
            ("W", "2026-08-05"),
            ("AR", "2026-08-16"),
            ("BB", 99999),
        ):
            row[columns[name]] = value
        rows.append(row)

    extra_tabs: list[dict[str, str]] = []
    extra_ranges: dict[str, list[list[object]]] = {}
    for key, (
        title,
        end,
        header_count,
        batch_row,
        batch_column,
        batch_label,
    ) in LV_WORKBOOK.sheets.items():
        if key == "summary":
            continue
        sheet_id = f"tab{len(extra_tabs) + 1}"
        extra_tabs.append({"sheet_id": sheet_id, "title": title})
        sheet_rows: list[list[object]] = [[None] * 30 for _ in range(header_count + 1)]
        sheet_rows[batch_row - 1][columns[batch_column]] = batch_label
        for address, label in LV_WORKBOOK.headers[key].items():
            cell = fullmatch(r"([A-Z]+)(\d+)", address)
            assert cell is not None
            column, row = cell.groups()
            sheet_rows[int(row) - 1][columns[column]] = label
        sheet_rows[-1][columns["A"]] = "LV-99701"
        sheet_rows[-1][columns["C"]] = 8
        if key == "ph":
            sheet_rows[2][columns["I"]] = "13hr"
            sheet_rows[-1][columns["I"]] = 6.81
        extra_ranges[f"{sheet_id}!A:{end}"] = sheet_rows
    include_extra = False

    async def http(_transport, request: Request) -> Response:
        path = request.url.path
        if path.endswith("/auth/v3/tenant_access_token/internal"):
            return Response(200, json={"code": 0, "tenant_access_token": "sample"})
        assert request.method == "GET"
        if path.endswith("/wiki/v2/spaces/get_node"):
            return Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "node": {
                            "obj_type": "sheet",
                            "obj_token": "syntheticLvWorkbook",
                        }
                    },
                },
            )
        if path.endswith("/sheets/query"):
            return Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "sheets": [
                            {"sheet_id": "summary", "title": "基础数据"},
                            {"sheet_id": "other", "title": "Sheet1"},
                            *(extra_tabs if include_extra else []),
                        ]
                    },
                },
            )
        range_name = path.rsplit("/values/", 1)[1]
        source_rows = rows if range_name == "summary!A:BE" else extra_ranges[range_name]
        return Response(
            200, json={"code": 0, "data": {"valueRange": {"values": source_rows}}}
        )

    monkeypatch.setattr(AsyncHTTPTransport, "handle_async_request", http)
    app, _ = acceptance_app(
        router,
        monkeypatch,
        "production:overview",
        actions=("sync_config",),
        scope_type="production_fermentation",
        visible_sections=["LV"],
    )
    async with AsyncSession(
        bind=await db_session.connection(), join_transaction_mode="create_savepoint"
    ) as writable:
        app.dependency_overrides[get_db] = lambda: writable
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers=_HEADER,
        ) as client:
            summary_only = await client.post(
                _PATH + "/sync",
                json={
                    "url": "https://example.feishu.cn/wiki/sampleWiki?sheet=other",
                    "app_id": "cli_lvtest",
                    "app_secret": "test-only",
                },
            )
            include_extra = True
            response = await client.post(_PATH + "/sync")
            repeated = await client.post(_PATH + "/sync")
            snapshot = await client.get(_PATH)
            rows[2][columns["W"]] = "其他日期"
            rejected = await client.post(_PATH + "/sync")
            after_rejection = await client.get(_PATH)
            denied = await client.get("/api/v1/production/mv/fermentation/source")

    assert summary_only.status_code == 200
    initial = summary_only.json()["data"]
    assert len(initial["sheets"]) == 1
    assert response.status_code == repeated.status_code == snapshot.status_code == 200
    result = response.json()["data"]
    assert denied.status_code == 403
    assert "app_secret" not in result
    assert result["version"] != initial["version"]
    assert len(result["sheets"]) == len(result["rows"]) == 12
    assert {sheet["section"] for sheet in result["sheets"]} == set(LV_WORKBOOK.sheets)
    source_by_section = {row["section"]: row for row in result["rows"]}
    assert [source_by_section["summary"]] == [
        {
            "section": "summary",
            "row": 5,
            "batch": "LV-99701",
            "values": {
                "A": "LV-99701",
                "V": "301B",
                "W": "2026-08-05",
                "AR": "2026-08-16",
                "BB": "99999",
            },
            "formulas": {},
        }
    ]
    assert source_by_section["materials"]["row"] == 4
    assert source_by_section["sterilization"]["row"] == 3
    assert source_by_section["biomass"]["batch"] == "LV-99701"
    assert source_by_section["ph"]["values"]["I"] == "6.81"
    assert source_by_section["sugarFeed"]["values"]["C"] == "8"
    assert snapshot.json()["data"]["version"] == result["version"]
    assert repeated.json()["data"]["sync_runs"][0]["outcome"] == "unchanged"
    assert rejected.status_code == 422
    preserved = after_rejection.json()["data"]
    assert preserved["version"] == result["version"]
    assert preserved["rows"] == result["rows"]
    assert preserved["sync_runs"][0]["outcome"] == "failed"


async def test_lv_source_requires_product_and_sync_permission(
    monkeypatch: MonkeyPatch,
) -> None:
    for product in ("MV", "LV"):
        app, _ = acceptance_app(
            router,
            monkeypatch,
            "production:overview",
            scope_type="production_fermentation",
            visible_sections=[product],
        )
        if product == "LV":
            monkeypatch.setattr(
                fermentation,
                "read_snapshot",
                AsyncMock(return_value=fa450_feishu.Fa450WorkbookSnapshot()),
            )
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers=_HEADER,
        ) as client:
            read = await client.get(_PATH)
            sync = await client.post(_PATH + "/sync")
        assert read.status_code == (200 if product == "LV" else 403)
        assert sync.status_code == 403
