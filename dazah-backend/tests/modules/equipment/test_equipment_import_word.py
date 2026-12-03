"""设备台账 Word 导入测试。

覆盖 Word 表格解析（合并单元格、多表格堆叠、标题行、嵌套表格、异常文件）、
.doc/.wps 转换的各失败分支，以及上传接口对 Excel / Word 的自动识别与存档回看。
"""

import io
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from docx import Document
from httpx import AsyncClient

from app.core.exceptions import AppException
from app.modules.equipment.service import equipment_import
from app.modules.equipment.service import equipment_ledger_word as word
from app.modules.equipment.service.equipment_ledger_archive import (
    parse_ledger_snapshot,
)

HEADERS = [
    "序号",
    "设备编号",
    "设备名称",
    "规格型号",
    "技术参数",
    "生产厂家",
    "出厂日期",
    "出厂编号",
    "入厂日期",
    "安装地点",
    "备注",
]

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DOCX_MIME = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)
IMPORT_URL = "/api/v1/equipment/equipments/import"
ARCHIVES_URL = "/api/v1/equipment/equipments/import-archives"


def _document(*tables: list[list[str]]) -> Any:
    """生成含若干等宽表格的 Word 文档。"""
    document = Document()
    for rows in tables:
        table = document.add_table(rows=len(rows), cols=len(rows[0]))
        for row_index, row in enumerate(rows):
            for column_index, value in enumerate(row):
                table.cell(row_index, column_index).text = value
    return document


def _bytes(document: Any) -> bytes:
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _row(number: str, name: str, location: str = "") -> list[str]:
    """一条与模板列顺序一致的台账数据行，未用列留空。"""
    return ["", number, name, "", "", "", "", "", "", location, ""]


def _parse(data: bytes) -> word.WordLedger:
    return word.parse_word_ledger(data, header_key=equipment_import.LEDGER_HEADER_KEY)


def _fake_conversion(docx: bytes) -> Any:
    """替换 soffice：把给定 .docx 写到输出目录并报告成功。"""

    def run(args: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        output_dir = Path(args[args.index("--outdir") + 1])
        (output_dir / "ledger.docx").write_bytes(docx)
        return subprocess.CompletedProcess(args, 0, "", "")

    return run


# ---------- 纯解析函数 ----------


def test_ledger_format_maps_word_suffixes() -> None:
    assert equipment_import.ledger_format(".xlsx") == "xlsx"
    assert equipment_import.ledger_format(".docx") == "word"
    assert equipment_import.ledger_format(".DOC") == "word"
    assert equipment_import.ledger_format(".wps") == "word"
    # 未知的后缀沿用 Excel 解析，由扩展名校验负责拦截
    assert equipment_import.ledger_format(".pdf") == "xlsx"


def test_normalize_header_ignores_all_whitespace() -> None:
    # Word 表头单元格内的换行与全角空格不影响列识别
    assert word.normalize_header("设备\n编号") == "设备编号"
    assert equipment_import._normalize_header(" 设 备\u3000编号 ") == "设备编号"
    assert equipment_import._normalize_header(None) == ""


def test_parse_reads_plain_table() -> None:
    data = _bytes(_document([HEADERS, _row("WD-001", "发酵罐", "201二车间")]))
    ledger = _parse(data)
    assert ledger.sheet_name == "表格 1"
    assert ledger.grid[0] == HEADERS
    assert ledger.grid[1][1] == "WD-001"
    # 单表格且无标题行时，快照与导入网格一致
    assert ledger.rows == ledger.grid
    assert ledger.merges == []
    assert len(ledger.col_widths) == len(HEADERS)


def test_parse_fills_merged_cells_and_reports_regions() -> None:
    document = _document([HEADERS] + [_row(f"WD-{i}", "离心机") for i in (1, 2, 3)])
    table = document.tables[0]
    table.cell(0, 0).merge(table.cell(0, 1)).text = "设备编号"
    table.cell(1, 9).merge(table.cell(3, 9)).text = "Word合并车间"
    ledger = _parse(_bytes(document))
    # 横向合并：锚点值填充到跨列的每一格
    assert ledger.rows[0][0] == ledger.rows[0][1] == "设备编号"
    # 纵向合并：锚点值填充到跨行的每一格
    assert [ledger.rows[index][9] for index in (1, 2, 3)] == ["Word合并车间"] * 3
    assert {"s": {"r": 0, "c": 0}, "e": {"r": 0, "c": 1}} in ledger.merges
    assert {"s": {"r": 1, "c": 9}, "e": {"r": 3, "c": 9}} in ledger.merges


def test_parse_fills_block_merge_spanning_rows_and_columns() -> None:
    rows = [HEADERS, _row("WD-1", "离心机", "甲车间"), _row("WD-2", "离心机")]
    document = _document(rows)
    table = document.tables[0]
    table.cell(1, 9).merge(table.cell(2, 10)).text = "乙车间"
    ledger = _parse(_bytes(document))
    assert [ledger.rows[1][9], ledger.rows[1][10], ledger.rows[2][9]] == [
        "乙车间",
        "乙车间",
        "乙车间",
    ]
    assert {"s": {"r": 1, "c": 9}, "e": {"r": 2, "c": 10}} in ledger.merges


def test_parse_stacks_ledger_tables_and_skips_others() -> None:
    cover = [["车间", "201二车间"], ["日期", "2024-05-01"]]
    title = ["设备台账（一）"] + [""] * (len(HEADERS) - 1)
    first = [title, HEADERS, _row("WD-001", "发酵罐")]
    second = [HEADERS, _row("WD-002", "离心机", "丙车间"), _row("WD-003", "干燥机")]
    document = _document(cover, first, second)
    table = document.tables[2]
    table.cell(1, 9).merge(table.cell(2, 9)).text = "丙车间"
    ledger = _parse(_bytes(document))

    # 导入网格：去掉标题行与重复表头，只留一份表头和全部数据行
    assert ledger.grid[0] == HEADERS
    assert [row[1] for row in ledger.grid[1:]] == ["WD-001", "WD-002", "WD-003"]
    # 快照：保留标题行，第二个表格的合并区域按前面表格的总行数（3）偏移
    assert ledger.sheet_name == "2 个表格"
    assert ledger.rows[0][0] == "设备台账（一）"
    assert len(ledger.rows) == 6
    assert {"s": {"r": 4, "c": 9}, "e": {"r": 5, "c": 9}} in ledger.merges
    # 封面信息表没有台账表头，不参与导入
    assert all("201二车间" not in cell for row in ledger.grid for cell in row)


def test_parse_pads_ragged_rows() -> None:
    document = _document([HEADERS, _row("WD-001", "发酵罐")])
    row = document.tables[0].rows[1]
    for tc in list(row._tr.tc_lst)[1:]:
        row._tr.remove(tc)
    ledger = _parse(_bytes(document))
    assert len(ledger.rows[0]) == len(ledger.rows[1]) == len(HEADERS)
    assert ledger.rows[1][0] == ""


def test_parse_ignores_nested_table_inside_cell() -> None:
    document = _document([HEADERS, _row("WD-001", "发酵罐")])
    cell = document.tables[0].cell(1, 10)
    cell.text = "外层备注"
    cell.add_table(rows=1, cols=1).cell(0, 0).text = "嵌套内容"
    ledger = _parse(_bytes(document))
    assert ledger.sheet_name == "表格 1"
    assert ledger.grid[1][10] == "外层备注"


def test_parse_accepts_header_with_line_break() -> None:
    document = _document([HEADERS, _row("WD-001", "发酵罐")])
    document.tables[0].cell(0, 1).text = "设备\n编号"
    grid, merged_fill = equipment_import.load_ledger_grid(
        _bytes(document), "word"
    )
    assert merged_fill == {}
    assert equipment_import._normalize_header(grid[0][1]) == "设备编号"


def test_parse_rejects_document_without_ledger_table() -> None:
    data = _bytes(_document([["车间", "201二车间"]]))
    with pytest.raises(AppException) as raised:
        _parse(data)
    assert raised.value.status_code == 400
    assert "未找到台账表格" in raised.value.message


def test_parse_rejects_invalid_bytes() -> None:
    with pytest.raises(AppException) as raised:
        _parse(b"not a word document")
    assert raised.value.status_code == 400
    assert "无法读取 Word 文档" in raised.value.message


def test_load_grid_reports_unreadable_excel() -> None:
    with pytest.raises(AppException) as raised:
        equipment_import.load_ledger_grid(b"broken bytes", "xlsx")
    assert raised.value.status_code == 400
    assert "无法读取 Excel 文件" in raised.value.message


def test_load_grid_reports_workbook_without_sheet(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        equipment_import.ledger_excel,
        "load_workbook",
        lambda *_args, **_kwargs: SimpleNamespace(active=None),
    )
    with pytest.raises(AppException) as raised:
        equipment_import.load_ledger_grid(b"xlsx", "xlsx")
    assert "Excel 中没有工作表" in raised.value.message


def test_snapshot_keeps_excel_default_and_supports_word() -> None:
    data = _bytes(_document([HEADERS, _row("WD-001", "发酵罐", "201二车间")]))
    snapshot = parse_ledger_snapshot(data, file_format="word")
    assert snapshot["sheet_name"] == "表格 1"
    assert snapshot["rows"][0] == HEADERS
    assert snapshot["row_count"] == 2
    assert snapshot["col_count"] == len(HEADERS)
    # 默认仍按 Excel 解析，Word 字节不会误入
    with pytest.raises(AppException):
        parse_ledger_snapshot(data)


# ---------- .doc / .wps 转换 ----------


def test_convert_legacy_word_runs_soffice_and_returns_docx(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[list[str]] = []

    def run(args: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        return _fake_conversion(b"DOCX")(args)

    monkeypatch.setattr(word.subprocess, "run", run)
    assert word.convert_legacy_word(b"OLE", ".WPS") == b"DOCX"
    args = calls[0]
    assert args[:5] == ["soffice", "--headless", "--convert-to", "docx", "--outdir"]
    assert args[-1].endswith("/ledger.wps")


@pytest.mark.parametrize(
    ("failure", "status_code", "fragment"),
    [
        ("busy", 503, "文档转换繁忙"),
        ("failed", 400, "无法转换 Word 文档"),
        ("no-output", 400, "无法转换 Word 文档"),
        ("missing-binary", 503, "文档转换服务不可用"),
        ("timeout", 504, "文档转换超时"),
    ],
)
def test_convert_legacy_word_reports_failures(
    monkeypatch: pytest.MonkeyPatch, failure: str, status_code: int, fragment: str
) -> None:
    def run(args: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        if failure == "missing-binary":
            raise FileNotFoundError("soffice")
        if failure == "timeout":
            raise subprocess.TimeoutExpired(args, 60)
        if failure == "busy":
            return subprocess.CompletedProcess(args, word.CONVERSION_BUSY_EXIT_CODE)
        if failure == "failed":
            return subprocess.CompletedProcess(args, 1)
        return subprocess.CompletedProcess(args, 0)  # 成功退出但没有产物

    monkeypatch.setattr(word.subprocess, "run", run)
    with pytest.raises(AppException) as raised:
        word.convert_legacy_word(b"OLE", ".doc")
    assert raised.value.status_code == status_code
    assert fragment in raised.value.message


# ---------- 接口：上传 Word → 入库 → 存档回看 ----------


async def test_import_accepts_word_and_archives_snapshot(
    client: AsyncClient, isolated_equipment_uploads: Any
) -> None:
    document = _document([HEADERS, _row("WD-001", "发酵罐", "201二车间")])
    # 表头「序号」「设备编号」横向合并为一格：先合并再写值，避免两段文字拼在一起
    table = document.tables[0]
    table.cell(0, 0).merge(table.cell(0, 1)).text = "设备编号"
    data = _bytes(document)

    response = await client.post(
        IMPORT_URL,
        files={"file": ("车间台账.docx", data, DOCX_MIME)},
        data={"workshop": "103"},
    )
    assert response.status_code == 200, response.text
    summary = response.json()["data"]
    assert summary["created"] == 1
    assert summary["failed"] == 0
    items = {
        item["equipment_no"]: item
        for item in (
            await client.get(
                "/api/v1/equipment/equipments",
                params={"keyword": "WD-001", "page": 1, "page_size": 20},
            )
        ).json()["data"]
    }
    assert items["WD-001"]["name"] == "发酵罐"
    assert items["WD-001"]["location_name"] == "201二车间"

    listing = (await client.get(ARCHIVES_URL, params={"workshop": "103"})).json()[
        "data"
    ]
    assert [item["file_name"] for item in listing] == ["车间台账.docx"]
    detail = (
        await client.get(f"{ARCHIVES_URL}/{summary['archive_id']}")
    ).json()["data"]
    assert detail["sheet_name"] == "表格 1"
    # 快照如实保留合并后的表头：锚点值填充到跨列的每一格
    assert detail["rows"][0] == ["设备编号", "设备编号", *HEADERS[2:]]
    assert detail["rows"][1][1] == "WD-001"
    assert detail["merges"] == [{"s": {"r": 0, "c": 0}, "e": {"r": 0, "c": 1}}]
    download = await client.get(f"{ARCHIVES_URL}/{summary['archive_id']}/file")
    assert download.content == data


async def test_import_applies_merged_location_to_every_row(
    client: AsyncClient, isolated_equipment_uploads: Any
) -> None:
    document = _document(
        [HEADERS, _row("WDM-001", "发酵罐"), _row("WDM-002", "离心机")]
    )
    table = document.tables[0]
    table.cell(1, 9).merge(table.cell(2, 9)).text = "Word合并车间"

    response = await client.post(
        IMPORT_URL,
        files={"file": ("ledger.docx", _bytes(document), DOCX_MIME)},
        data={"workshop": "103"},
    )
    assert response.status_code == 200, response.text
    summary = response.json()["data"]
    assert summary["created"] == 2
    assert summary["locations_created"] == 1
    items = {
        item["equipment_no"]: item
        for item in (
            await client.get(
                "/api/v1/equipment/equipments",
                params={"keyword": "WDM-00", "page": 1, "page_size": 20},
            )
        ).json()["data"]
    }
    assert {items["WDM-001"]["location_name"], items["WDM-002"]["location_name"]} == {
        "Word合并车间"
    }


async def test_import_converts_legacy_doc_and_keeps_original(
    client: AsyncClient,
    isolated_equipment_uploads: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    docx = _bytes(_document([HEADERS, _row("WDD-001", "干燥箱", "201二车间")]))
    monkeypatch.setattr(word.subprocess, "run", _fake_conversion(docx))
    original = b"\xd0\xcf\x11\xe0 fake legacy doc"

    response = await client.post(
        IMPORT_URL,
        files={"file": ("老台账.doc", original, "application/msword")},
        data={"workshop": "103"},
    )
    assert response.status_code == 200, response.text
    summary = response.json()["data"]
    assert summary["created"] == 1
    # 存档与原件下载保留用户上传的 .doc，而不是转换后的 .docx
    download = await client.get(f"{ARCHIVES_URL}/{summary['archive_id']}/file")
    assert download.content == original


async def test_import_rejects_word_without_ledger_table(
    client: AsyncClient, isolated_equipment_uploads: Any
) -> None:
    data = _bytes(_document([["车间", "201二车间"]]))
    response = await client.post(
        IMPORT_URL, files={"file": ("ledger.docx", data, DOCX_MIME)}
    )
    assert response.status_code == 400
    assert "未找到台账表格" in response.text
    listing = (await client.get(ARCHIVES_URL)).json()["data"]
    assert listing == []


async def test_import_rejects_unsupported_extension(
    client: AsyncClient, isolated_equipment_uploads: Any
) -> None:
    response = await client.post(
        IMPORT_URL, files={"file": ("ledger.pdf", b"%PDF-1.4", "application/pdf")}
    )
    assert response.status_code == 400
    assert "不支持的文件类型" in response.text


@pytest.mark.parametrize(
    ("name", "mime", "size", "limit"),
    [
        ("ledger.xlsx", XLSX_MIME, 2 * 1024 * 1024 + 1, "2MB"),
        ("ledger.docx", DOCX_MIME, 10 * 1024 * 1024 + 1, "10MB"),
    ],
)
async def test_import_enforces_size_limit_per_file_type(
    client: AsyncClient,
    isolated_equipment_uploads: Any,
    name: str,
    mime: str,
    size: int,
    limit: str,
) -> None:
    response = await client.post(
        IMPORT_URL, files={"file": (name, b"x" * size, mime)}
    )
    assert response.status_code == 413
    assert limit in response.text


async def test_import_folds_cell_line_breaks_and_placeholders(
    client: AsyncClient, isolated_equipment_uploads: Any
) -> None:
    # Word 单元格里的硬换行：单行列折叠成空格入库；「—」等占位符与
    # 空单元格一样视为未填
    row = _row("WD-017", "恒温摇床", "201二车间")
    row[3] = "2匹\nKFR-50GW/DY-IA(R2)"  # 规格型号
    row[4] = "—"  # 技术参数
    row[5] = "-"  # 生产厂家
    row[7] = "BEQ6M\n20030"  # 出厂编号
    row[10] = "—"  # 备注
    response = await client.post(
        IMPORT_URL,
        files={"file": ("车间台账.docx", _bytes(_document([HEADERS, row])), DOCX_MIME)},
        data={"workshop": "103"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["created"] == 1

    listing = (
        await client.get(
            "/api/v1/equipment/equipments",
            params={"keyword": "WD-017", "page": 1, "page_size": 20},
        )
    ).json()["data"]
    assert len(listing) == 1
    item = listing[0]
    assert item["model"] == "2匹 KFR-50GW/DY-IA(R2)"
    assert item["factory_no"] == "BEQ6M 20030"
    assert item["manufacturer"] is None
    assert item["description"] is None
    assert item["technical_params"] is None
