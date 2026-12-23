"""排产飞书同步单元测试：快照规范化 / merges 映射 / 原件导出 / 存档编排。"""

import json
import uuid
from datetime import UTC, datetime
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.styles import PatternFill

from app.modules.production import schedule_excel_service, schedule_feishu_sync
from app.modules.production.schedule_excel_models import ScheduleExcelArchive


@pytest.fixture
def schedule_source(monkeypatch, tmp_path, db_session):
    """Use a unique product and roll back even when the archive service commits."""
    code = uuid.uuid4().hex
    monkeypatch.setitem(schedule_feishu_sync.PRODUCT_CODES, code, code)
    monkeypatch.setattr(db_session, "commit", db_session.flush)
    add = db_session.add

    def timestamp_archive(record):
        # PostgreSQL 的 now() 在同一个回滚事务内不变，模拟多次独立提交。
        if isinstance(record, ScheduleExcelArchive):
            record.created_at = datetime.now(UTC)
        add(record)

    monkeypatch.setattr(db_session, "add", timestamp_archive)
    config = SimpleNamespace(
        product_name=code,
        app_id="app",
        encrypted_app_secret="fixture",
        bitable_app_token="book",
        table_id="sheet",
    )
    snapshot = dict(
        sheet_name="计划",
        rows=[["计划", ""], ["备注", "甲"]],
        merges=[],
        col_widths=[80, 80],
        row_count=2,
        col_count=2,
    )
    download = AsyncMock(return_value=b"workbook")
    for name, method in {
        "_fetch_schedule_snapshot": AsyncMock(return_value=snapshot),
        "_download_feishu_workbook": download,
        "_tenant_headers_for": AsyncMock(return_value={}),
        "decrypt_secret": lambda _: "fixture",
        "get_settings": lambda: SimpleNamespace(UPLOAD_DIR=str(tmp_path)),
    }.items():
        monkeypatch.setattr(schedule_feishu_sync, name, method)
    board = schedule_excel_service.fermentation_board_service
    monkeypatch.setattr(
        board,
        "merge_schedule_rows_for_product",
        lambda rows, old, *args, **kwargs: (
            old,
            {"recognized": True, "discarded_changes": [], "frozen_columns": 1},
        ),
    )
    return config, snapshot, download


async def test_only_changed_source_is_archived(schedule_source, db_session, tmp_path):
    config, snapshot, download = schedule_source

    async def run():
        return await schedule_feishu_sync.sync_schedule_excel(config, db_session)

    first = await run()
    snapshot["rows"] = [["计划", "", ""], ["备注", "甲", ""], ["", "", ""]]
    snapshot.update(row_count=3, col_count=3, col_widths=[88, 80, 80])
    config.encrypted_app_secret = "rotated"
    same = await run()
    assert same["archive_id"] == first["archive_id"]
    assert same["archive_status"] == "unchanged"
    download.assert_awaited_once()
    assert len(list(tmp_path.rglob("*.xlsx"))) == 1

    # A frozen historical cell differs from the source even after a successful sync.
    snapshot["rows"][1][1] = "乙"
    second = await run()
    assert second["archive_id"] != first["archive_id"]
    assert (await run())["archive_id"] == second["archive_id"]
    snapshot["rows"][1][1] = "甲"
    reverted = await run()
    assert reverted["archive_id"] not in {first["archive_id"], second["archive_id"]}
    config.table_id = "replacement"
    replacement = await run()
    assert replacement["archive_id"] != reverted["archive_id"]
    assert download.await_count == 4


async def test_unchanged_sheet_preserves_manual_upload(schedule_source, db_session):
    config, snapshot, download = schedule_source
    run = schedule_feishu_sync.sync_schedule_excel
    first = await run(config, db_session)
    manual, _ = await schedule_excel_service.create_archive(
        db_session,
        product_code=config.product_name,
        file_name=first["file_name"],
        original_path="schedule_excel/manual.xlsx",
        **snapshot,
    )
    assert (await run(config, db_session))["archive_id"] == first["archive_id"]
    latest = (
        await schedule_excel_service.fermentation_board_service.load_latest_archive(
            db_session,
            product_code=config.product_name,
        )
    )
    assert latest.id == manual.id
    download.assert_awaited_once()


async def test_snapshot_retry_recovers_original_once(
    schedule_source, db_session, tmp_path
):
    config, _, download = schedule_source
    error = schedule_feishu_sync.ScheduleFeishuSyncError("无权限")
    download.side_effect = [error, error, b"recovered"]
    run = schedule_feishu_sync.sync_schedule_excel
    first = await run(config, db_session)
    assert first["file_name"].startswith("飞书排产快照")
    for expected in ("pending_export", "recovered", "unchanged"):
        result = await run(config, db_session)
        assert result["archive_status"] == expected
        assert result["archive_id"] == first["archive_id"]
    archive = await db_session.get(ScheduleExcelArchive, uuid.UUID(first["archive_id"]))
    assert archive.file_name.startswith("飞书排产导出")
    assert (tmp_path / archive.original_path).read_bytes() == b"recovered"
    assert download.await_count == 3


async def test_empty_sheet_never_overwrites_schedule(schedule_source, db_session):
    config, snapshot, download = schedule_source
    snapshot["rows"] = [["", " "]]
    with pytest.raises(schedule_feishu_sync.ScheduleFeishuSyncError, match="为空"):
        await schedule_feishu_sync.sync_schedule_excel(config, db_session)
    download.assert_not_awaited()


async def test_legacy_and_deleted_archives(schedule_source, db_session):
    config, snapshot, download = schedule_source
    run = schedule_feishu_sync.sync_schedule_excel
    first = await run(config, db_session)
    archive = await db_session.get(ScheduleExcelArchive, uuid.UUID(first["archive_id"]))
    archive.feishu_fingerprint = None
    await db_session.flush()
    assert (await run(config, db_session))["archive_status"] == "unchanged"
    await db_session.refresh(archive)
    assert archive.feishu_fingerprint
    assert (
        schedule_excel_service.serialize_archive_summary(archive)["source"] == "feishu"
    )
    archive.is_deleted = True
    await db_session.flush()
    assert (await run(config, db_session))["archive_id"] != first["archive_id"]
    assert download.await_count == 2


async def test_source_changed_while_exporting(
    monkeypatch, schedule_source, db_session, tmp_path
):
    config, snapshot, _ = schedule_source
    fetch = AsyncMock(side_effect=[snapshot, {**snapshot, "rows": [["new"]]}])
    monkeypatch.setattr(schedule_feishu_sync, "_fetch_schedule_snapshot", fetch)
    with pytest.raises(schedule_feishu_sync.ScheduleFeishuSyncError, match="导出期间"):
        await schedule_feishu_sync.sync_schedule_excel(config, db_session)
    assert not list(tmp_path.rglob("*.xlsx"))
    assert (
        await schedule_feishu_sync._latest_feishu(db_session, config.product_name)
        is None
    )


def test_meaningful_merge_changes_and_interior_blanks():
    config = SimpleNamespace(bitable_app_token="book", table_id="tab")
    rows = [["A", "", "B"], ["C"]]
    first = {"s": {"r": 0, "c": 0}, "e": {"r": 0, "c": 1}}
    second = {"s": {"r": 1, "c": 0}, "e": {"r": 1, "c": 1}}
    trailing = {"s": {"r": 8, "c": 0}, "e": {"r": 8, "c": 1}}
    digest = schedule_feishu_sync._fingerprint
    assert digest(config, rows, [first, second]) == digest(
        config, rows, [second, first, trailing]
    )
    assert digest(config, rows, [first]) != digest(config, rows, [])
    assert digest(config, rows, []) != digest(config, [["A", "B"], ["C"]], [])
    assert digest(config, rows, []) != digest(config, [[], *rows], [])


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
            return FakeResponse({"data": {"valueRange": {"values": grid_values}}})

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
        schedule_feishu_sync.httpx, "AsyncClient", _fake_client(meta_sheets, grid)
    )

    snapshot = await schedule_feishu_sync._fetch_schedule_snapshot(
        "spreadsheet-token", "EIOdfH", {"Authorization": "Bearer test"}
    )

    assert snapshot["sheet_name"] == "2026.11.22"
    assert snapshot["row_count"] == 3
    assert snapshot["col_count"] == 4
    assert snapshot["rows"][0] == [
        "102车间2026年12月份多拉计划",
        "",
        "",
        "",
    ]
    assert snapshot["rows"][1][2] == ""  # None → ""
    assert snapshot["rows"][2][0] == ""
    assert snapshot["merges"] == [
        {"s": {"r": 0, "c": 0}, "e": {"r": 0, "c": 3}},
    ]
    assert snapshot["col_widths"] == [80] * 4


@pytest.mark.parametrize(
    "rows",
    [
        [["A"], ["B"]],
        [["A", "B", "C"]],
        ["invalid"],
        {"row": ["A"]},
    ],
)
async def test_snapshot_rejects_inconsistent_range(monkeypatch, rows) -> None:
    meta = [{"sheetId": "one", "rowCount": 1, "columnCount": 2}]
    monkeypatch.setattr(
        schedule_feishu_sync.httpx, "AsyncClient", _fake_client(meta, rows)
    )
    with pytest.raises(
        schedule_feishu_sync.ScheduleFeishuSyncError, match="工作表范围"
    ):
        await schedule_feishu_sync._fetch_schedule_snapshot("fixture", "one", {})


async def test_snapshot_rejects_unknown_sheet(monkeypatch) -> None:
    """选定 sheetId 不存在时报错并列出可选工作表。"""
    meta_sheets = [
        {"sheetId": "inWpMB", "title": "2026.10.05", "rowCount": 3, "columnCount": 4}
    ]
    monkeypatch.setattr(
        schedule_feishu_sync.httpx,
        "AsyncClient",
        _fake_client(meta_sheets, []),
    )

    with pytest.raises(schedule_feishu_sync.ScheduleFeishuSyncError) as exc:
        await schedule_feishu_sync._fetch_schedule_snapshot(
            "spreadsheet-token", "NOEXIST", {"Authorization": "Bearer test"}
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


@pytest.mark.parametrize(
    ("product_name", "product_code", "mode"),
    [
        ("多拉菌素", "DR", "official"),
        ("霉酚酸", "MC", "official"),
        ("L-苯丙氨酸", "FA", "official"),
        ("盐酸林可霉素", "LN", "official"),
        ("洛伐他汀", "LV", "official"),
        ("美伐他汀", "MV", "official"),
        ("L-色氨酸", "TY", "official"),
        ("MC", "MC", "official"),
        ("美伐他汀", "MV", "fallback"),
        ("洛伐他汀", "LV", "wrong_sheet"),
        ("霉酚酸", "MC", "rejected"),
        ("未知产品", None, "unsupported"),
        ("2%氟苯尼考预混剂", None, "unsupported"),
    ],
)
async def test_sync_schedule_excel_writes_archive_and_original(
    monkeypatch, tmp_path, product_name: str, product_code: str | None, mode: str
) -> None:
    monkeypatch.setattr(
        schedule_feishu_sync, "_latest_feishu", AsyncMock(return_value=None)
    )
    snapshot = {
        "sheet_name": "2026.11.22",
        "rows": [["102车间", "DR-26046"], ["日期", "1"]],
        "merges": [],
        "col_widths": [80, 80],
        "row_count": 2,
        "col_count": 2,
    }
    config = SimpleNamespace(
        product_name=product_name,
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
    workbook = Workbook()
    worksheet = workbook.active
    assert worksheet is not None
    worksheet.title = "2026.11.22"
    worksheet["A1"] = "=1+1"
    worksheet["A1"].fill = PatternFill(fill_type="solid", fgColor="FFDD00")
    workbook.create_sheet("其他工作表")
    buffer = BytesIO()
    workbook.save(buffer)
    exported = buffer.getvalue()
    download = AsyncMock(return_value=exported)
    if mode == "fallback":
        download.side_effect = schedule_feishu_sync.ScheduleFeishuSyncError(
            "无导出权限"
        )
    monkeypatch.setattr(schedule_feishu_sync, "_download_feishu_workbook", download)
    headers = {"Authorization": "Bearer test"}
    monkeypatch.setattr(
        schedule_feishu_sync, "_tenant_headers_for", AsyncMock(return_value=headers)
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
    archive = SimpleNamespace(id=uuid.uuid4(), file_name="飞书排产导出_20261202.xlsx")
    create_archive = AsyncMock(return_value=(archive, {"recognized": True}))
    monkeypatch.setattr(
        schedule_excel_service,
        "create_archive",
        create_archive,
    )

    if mode == "wrong_sheet":
        snapshot["rows"] = [
            ["说明"],
            ["2025年11月27日～2025年12月26日 103车间FA450T罐排产"],
        ]
        with pytest.raises(ValueError, match="苯丙氨酸.*洛伐他汀"):
            await schedule_feishu_sync.sync_schedule_excel(config, SimpleNamespace())
        download.assert_not_awaited()
        create_archive.assert_not_awaited()
        assert not list(tmp_path.iterdir())
        return
    if mode == "unsupported":
        with pytest.raises(ValueError, match="该产品不支持排产同步"):
            await schedule_feishu_sync.sync_schedule_excel(config, SimpleNamespace())
        download.assert_not_awaited()
        create_archive.assert_not_awaited()
        return
    if mode == "rejected":
        create_archive.side_effect = ValueError("排产表校验失败")
        with pytest.raises(ValueError, match="排产表校验失败"):
            await schedule_feishu_sync.sync_schedule_excel(config, SimpleNamespace())
        assert not list(tmp_path.rglob("*.xlsx"))
        return

    result = await schedule_feishu_sync.sync_schedule_excel(config, SimpleNamespace())

    assert result["archive_id"] == str(archive.id)
    assert result["sheet"] == "2026.11.22"
    kwargs = create_archive.await_args.kwargs
    assert kwargs["product_code"] == product_code
    assert kwargs["sheet_name"] == "2026.11.22"
    assert kwargs["rows"] == snapshot["rows"]
    stored = (tmp_path / kwargs["original_path"]).read_bytes()
    download.assert_awaited_once_with("sheet-token", headers)
    if mode == "official":
        assert kwargs["file_name"].startswith("飞书排产导出_")
        assert stored == exported
    else:
        assert kwargs["file_name"].startswith("飞书排产快照_")
        workbook = load_workbook(BytesIO(stored))
        assert workbook.sheetnames == ["2026.11.22"]
        workbook.close()


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        (None, None),
        ("scope", "导出权限"),
        ("scope-http-400", "未开通导出云文档权限.*99991672"),
        ("bad-parameter", "创建导出任务失败.*1069904"),
        ("job", "任务失败"),
        ("timeout", "导出超时"),
        ("invalid", "有效的 Excel"),
        ("size", "超过 32 MB"),
    ],
)
async def test_feishu_workbook_export_protocol(monkeypatch, failure, message) -> None:
    workbook = Workbook()
    workbook.create_sheet("第二张工作表")
    buffer = BytesIO()
    workbook.save(buffer)
    content = buffer.getvalue()
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.headers["authorization"] == "Bearer fixture"
        path = request.url.path
        if request.method == "POST":
            assert path.endswith("/export_tasks")
            assert json.loads(request.content) == {
                "type": "sheet",
                "file_extension": "xlsx",
                "token": "sheet-fixture",
            }
            if failure == "scope":
                return httpx.Response(403, json={"code": 1069902})
            if failure == "scope-http-400":
                return httpx.Response(400, json={"code": 99991672})
            if failure == "bad-parameter":
                return httpx.Response(400, json={"code": 1069904})
            return httpx.Response(200, json={"code": 0, "data": {"ticket": "task-1"}})
        if path.endswith("/export_tasks/task-1"):
            assert request.url.params["token"] == "sheet-fixture"
            if failure == "timeout":
                raise httpx.ReadTimeout("simulated timeout")
            status = 3 if failure == "job" else 2 if len(requests) == 2 else 0
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "result": {
                            "job_status": status,
                            "file_token": "exported-file",
                        }
                    },
                },
            )
        assert path.endswith("/export_tasks/file/exported-file/download")
        body = b"not an xlsx" if failure == "invalid" else content
        return httpx.Response(200, content=body)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        schedule_feishu_sync.httpx,
        "AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(respond), **kwargs),
    )
    monkeypatch.setattr(schedule_feishu_sync, "_EXPORT_POLL_SECONDS", 0)
    if failure == "size":
        monkeypatch.setattr(schedule_feishu_sync, "_MAX_EXPORT_BYTES", len(content) - 1)
    if message:
        with pytest.raises(schedule_feishu_sync.ScheduleFeishuSyncError, match=message):
            await schedule_feishu_sync._download_feishu_workbook(
                "sheet-fixture", {"Authorization": "Bearer fixture"}
            )
    else:
        result = await schedule_feishu_sync._download_feishu_workbook(
            "sheet-fixture", {"Authorization": "Bearer fixture"}
        )
        assert result == content
        assert [request.method for request in requests] == ["POST", "GET", "GET", "GET"]
