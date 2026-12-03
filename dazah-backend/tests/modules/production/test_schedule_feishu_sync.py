"""排产飞书同步单元测试：快照规范化 / merges 映射 / 原件导出 / 存档编排。"""

import uuid
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from openpyxl import load_workbook

from app.modules.production import schedule_excel_service, schedule_feishu_sync


def _fake_client(meta_sheets: list[dict], grid_values: list[list]) -> type:
    """伪造 httpx.AsyncClient：metainfo 与 values 两个 GET 返回 canned 数据。"""

    class FakeResponse:
        def __init__(self, payload: dict) -> None:
            self.status_code = 200
            self._payload = payload

        def json(self) -> dict:
            return self._payload

    class FakeAsyncClient:
        def __init__(self, **_: object) -> None:
            self._calls: list[str] = []

        async def __aenter__(self) -> "FakeAsyncClient":
            return self

        async def __aexit__(self, *exc: object) -> None:
            return None

        async def get(self, url: str, **_: object) -> FakeResponse:
            self._calls.append(url)
            if "/metainfo" in url:
                return FakeResponse(
                    {"data": {"sheets": meta_sheets, "title": "排产表"}}
                )
            return FakeResponse(
                {"data": {"valueRange": {"values": grid_values}}}
            )

    return FakeAsyncClient


async def test_snapshot_normalizes_none_and_maps_merges(monkeypatch) -> None:
    """空单元格规范化为 ""、merges 映射为 0 基 s/e、列宽回退默认 80。"""
    meta_sheets = [
        {
            "sheetId": "EIOdfH",
            "title": "2026.11.22",
            "rowCount": 3,
            "columnCount": 4,
            "merges": [
                {
                    "startRowIndex": 0,
                    "startColumnIndex": 0,
                    "rowCount": 1,
                    "columnCount": 4,
                },
            ],
        }
    ]
    grid = [
        ["102车间2026年12月份多拉计划", None, None, None],
        ["日期", "1", None, "3"],
        [None, "DR-26046", None, None],
    ]
    monkeypatch.setattr(
        schedule_feishu_sync,
        "_tenant_headers_for",
        AsyncMock(return_value={"Authorization": "Bearer test"}),
    )
    monkeypatch.setattr(
        schedule_feishu_sync.httpx, "AsyncClient", _fake_client(meta_sheets, grid)
    )

    snapshot = await schedule_feishu_sync._fetch_schedule_snapshot(
        "app", "secret", "spreadsheet-token", "EIOdfH"
    )

    assert snapshot["sheet_name"] == "2026.11.22"
    assert snapshot["row_count"] == 3
    assert snapshot["col_count"] == 4
    assert snapshot["rows"][0] == [
        "102车间2026年12月份多拉计划", "", "", "",
    ]
    assert snapshot["rows"][1][2] == ""  # None → ""
    assert snapshot["rows"][2][0] == ""
    assert snapshot["merges"] == [
        {"s": {"r": 0, "c": 0}, "e": {"r": 0, "c": 3}},
    ]
    assert snapshot["col_widths"] == [80] * 4


async def test_snapshot_rejects_unknown_sheet(monkeypatch) -> None:
    """选定 sheetId 不存在时报错并列出可选工作表。"""
    meta_sheets = [{"sheetId": "inWpMB", "title": "2026.10.05",
                    "rowCount": 3, "columnCount": 4}]
    monkeypatch.setattr(
        schedule_feishu_sync,
        "_tenant_headers_for",
        AsyncMock(return_value={"Authorization": "Bearer test"}),
    )
    monkeypatch.setattr(
        schedule_feishu_sync.httpx,
        "AsyncClient",
        _fake_client(meta_sheets, []),
    )

    with pytest.raises(schedule_feishu_sync.ScheduleFeishuSyncError) as exc:
        await schedule_feishu_sync._fetch_schedule_snapshot(
            "app", "secret", "spreadsheet-token", "NOEXIST"
        )
    assert "2026.10.05" in str(exc.value)


def test_export_snapshot_xlsx_roundtrip(tmp_path) -> None:
    """原件导出：值 / 合并区域 / 列宽写回 .xlsx，可被 openpyxl 读回。"""
    snapshot = {
        "sheet_name": "2026.11.22",
        "rows": [["102车间", "", "", ""], ["日期", "1", "2", "3"]],
        "merges": [
            {"s": {"r": 0, "c": 0}, "e": {"r": 0, "c": 3}},
            {"s": {"r": 1, "c": 1}, "e": {"r": 1, "c": 1}},
        ],
        "col_widths": [80, 80, 80, 80],
        "row_count": 2,
        "col_count": 4,
    }
    content = schedule_feishu_sync.export_snapshot_xlsx(snapshot)
    wb = load_workbook(BytesIO(content))
    ws = wb.active
    assert ws.title == "2026.11.22"
    assert ws["A1"].value == "102车间"
    assert ws["D2"].value == "3"
    merged = [str(rng) for rng in ws.merged_cells.ranges]
    assert "A1:D1" in merged


def test_product_code_for_maps_doramectin() -> None:
    """多拉菌素 → DR；未知产品名原样返回。"""
    assert schedule_feishu_sync._product_code_for(
        SimpleNamespace(product_name="多拉菌素")
    ) == "DR"
    assert schedule_feishu_sync._product_code_for(
        SimpleNamespace(product_name="未知产品")
    ) == "未知产品"


async def test_sync_schedule_excel_writes_archive_and_original(
    monkeypatch, tmp_path
) -> None:
    """同步编排：读快照 → 写原件 → 走 create_archive（product_code 派生）。"""
    snapshot = {
        "sheet_name": "2026.11.22",
        "rows": [["102车间", "DR-26046"], ["日期", "1"]],
        "merges": [],
        "col_widths": [80, 80],
        "row_count": 2,
        "col_count": 2,
    }
    config = SimpleNamespace(
        product_name="多拉菌素",
        app_id="cli_test",
        encrypted_app_secret="encrypted",
        bitable_app_token="sheet-token",
        table_id="EIOdfH",
    )
    monkeypatch.setattr(
        schedule_feishu_sync,
        "_fetch_schedule_snapshot",
        AsyncMock(return_value=snapshot),
    )
    monkeypatch.setattr(
        schedule_feishu_sync,
        "decrypt_secret",
        lambda _: "secret",
    )
    monkeypatch.setattr(
        schedule_feishu_sync,
        "get_settings",
        lambda: SimpleNamespace(UPLOAD_DIR=str(tmp_path)),
    )
    archive = SimpleNamespace(
        id=uuid.uuid4(), file_name="飞书排产同步_20261202.xlsx"
    )
    create_archive = AsyncMock(return_value=(archive, {"recognized": True}))
    monkeypatch.setattr(
        schedule_excel_service,
        "create_archive",
        create_archive,
    )

    result = await schedule_feishu_sync.sync_schedule_excel(config, SimpleNamespace())

    assert result["archive_id"] == str(archive.id)
    assert result["sheet"] == "2026.11.22"
    kwargs = create_archive.await_args.kwargs
    assert kwargs["product_code"] == "DR"
    assert kwargs["sheet_name"] == "2026.11.22"
    assert kwargs["file_name"].startswith("飞书排产同步_")
    # 同步原件已写入配置的上传目录
    assert any(tmp_path.rglob("feishu-*.xlsx"))
