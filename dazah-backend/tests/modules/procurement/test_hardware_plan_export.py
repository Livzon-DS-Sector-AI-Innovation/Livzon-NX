"""五金计划核对结果导出：原表内容与格式保持不变，只在末尾追加两列。"""

import io
from datetime import UTC, datetime
from typing import cast
from unittest.mock import AsyncMock

import openpyxl
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.procurement import hardware_plan_service as service
from app.modules.procurement.error_contract import (
    ProcurementErrorCode,
    ProcurementOperationError,
)
from app.modules.warehouse.public_api import HardwareStockLotLookup

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _workbook_bytes() -> bytes:
    """模拟一份部门分段、带合并与样式的月计划。"""
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "五金"
    sheet.merge_cells("A1:E1")
    sheet["A1"] = "2026年12月五金申购计划"
    header = ["物料编码", "物料描述", "单位", "请购数量", "备注"]
    for index, title in enumerate(header, start=1):
        cell = sheet.cell(row=2, column=index, value=title)
        cell.font = openpyxl.styles.Font(bold=True)
    sheet.cell(row=3, column=1, value="51019228")
    sheet.cell(row=3, column=2, value="机封,109-18")
    sheet.cell(row=3, column=3, value="套")
    sheet.cell(row=3, column=4, value=5)
    sheet.cell(row=3, column=5, value="李四 13800000000")
    sheet.cell(row=4, column=1, value="51019228")
    sheet.cell(row=4, column=2, value="机封,109-18")
    sheet.cell(row=4, column=3, value="套")
    sheet.cell(row=4, column=4, value=3)
    sheet.cell(row=5, column=1, value="51015801")
    sheet.cell(row=5, column=2, value="机封,109-20")
    sheet.cell(row=5, column=3, value="套")
    sheet.cell(row=5, column=4, value=2)
    sheet.cell(row=6, column=1, value="污水处理车间合计")
    sheet.cell(row=6, column=4, value=10)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _install_table(monkeypatch: pytest.MonkeyPatch) -> None:
    """用真实解析器出表，只替换仓储库存查询（无库存场景）。"""
    async def fake_lookup(db, *, material_codes, material_names=()):
        return HardwareStockLotLookup(
            lots=(),
            codes_by_name={},
            synced_at=datetime(2026, 11, 30, 0, 18, tzinfo=UTC),
            unsynced_pages=(),
            unsynced_locations=(),
        )

    monkeypatch.setattr(
        service.warehouse_public_api,
        "get_hardware_stock_lots_by_material_codes",
        AsyncMock(side_effect=fake_lookup),
    )


async def test_export_appends_only_two_columns_and_keeps_the_rest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    content = _workbook_bytes()
    _install_table(monkeypatch)

    payload, output_name = await service.render_hardware_plan_workbook(
        cast(AsyncSession, None),
        content=content,
        extension=".xlsx",
        file_name="12月计划.xlsx",
    )

    # 文件名带核对时间戳（库存随时在变，标注快照时点）
    # 文件名格式：核对_YYYYMMDD_HHMM_原名（两段时间戳：日期_时分）
    date_part, _, rest = output_name.removeprefix("核对_").partition("_")
    time_part, _, original = rest.partition("_")
    assert len(date_part) == 8 and date_part.isdigit()
    assert len(time_part) == 4 and time_part.isdigit()
    assert original == "12月计划.xlsx"
    original_wb = openpyxl.load_workbook(io.BytesIO(content))
    exported = openpyxl.load_workbook(io.BytesIO(payload))
    original_sheet = original_wb["五金"]
    exported_sheet = exported["五金"]

    # 原表的每个单元格都保持原值；标题行只有两个新标题
    differences = []
    for row in original_sheet.iter_rows():
        for cell in row:
            if cell.value != exported_sheet[cell.coordinate].value:
                differences.append(cell.coordinate)
    assert differences == []
    assert exported_sheet.cell(row=2, column=6).value == "库存情况"
    assert exported_sheet.cell(row=2, column=7).value == "建议采购数量"
    assert exported_sheet.merged_cells.ranges == original_sheet.merged_cells.ranges
    assert exported_sheet.cell(row=2, column=6).font.b == original_sheet.cell(
        row=2, column=5
    ).font.b

    # 同一编码的两行都拿到该组的结论（请购 5+3=8，无库存 → 建议采购 8）；合计行保持空白
    remark_3 = exported_sheet.cell(row=3, column=6).value
    remark_4 = exported_sheet.cell(row=4, column=6).value
    assert remark_3 == remark_4
    assert "无库存" in str(remark_3)
    assert exported_sheet.cell(row=3, column=7).value == 8
    assert exported_sheet.cell(row=4, column=7).value == 8
    assert exported_sheet.cell(row=6, column=6).value is None
    assert exported_sheet.cell(row=6, column=7).value is None


async def test_export_rejects_legacy_xls(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ProcurementOperationError) as excinfo:
        await service.render_hardware_plan_workbook(
            cast(AsyncSession, None),
            content=b"legacy",
            extension=".xls",
            file_name="old.xls",
        )

    assert excinfo.value.status == 422
    assert excinfo.value.code is ProcurementErrorCode.INVALID_TABLE
    assert ".xls" in str(excinfo.value)
