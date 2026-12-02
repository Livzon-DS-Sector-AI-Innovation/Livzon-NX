"""历史价格导入：表头识别（规则/AI）、行构建与 row_key 指纹保真。"""

import hashlib
from io import BytesIO
from unittest.mock import AsyncMock

import openpyxl
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.procurement import price_history_import as importer
from app.modules.procurement.error_contract import (
    ProcurementErrorCode,
    ProcurementOperationError,
)


def build_workbook(
    rows: list[list[object]],
    *,
    title_rows: list[list[object]] | None = None,
    sheet_name: str = "Sheet1",
) -> bytes:
    workbook = openpyxl.Workbook()
    worksheet = workbook.active
    worksheet.title = sheet_name
    for row in title_rows or []:
        worksheet.append(row)
    for row in rows:
        worksheet.append(row)
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def build_stock_workbook() -> bytes:
    """收发存报表风格：物品/批次成本/采购接收+退货，表头前有日期行。"""
    import datetime as dt

    return build_workbook(
        title_rows=[
            [
                "日期从:",
                dt.datetime(2021, 1, 1),
                "日期至:",
                dt.datetime(2021, 12, 31),
            ]
        ],
        rows=[
            [
                "组织",
                "子库存",
                "物品",
                "物品描述",
                "物料别名",
                "主单位",
                "物料类别",
                "成本类别",
                "批次",
                "供应商名称",
                "批次成本",
                "采购接收数量",
                "采购退货数量",
            ],
            [
                "N02 组织",
                "C03 五金备件仓",
                51000509.0,
                "硅胶板（3mm）",
                "硅胶板",
                "m2",
                "五金机械.默认",
                "五金备件",
                "102/12-02",
                "宁夏湘宁和机电设备有限公司",
                163.716814,
                2.0,
                0.0,
            ],
            [
                "N02 组织",
                "C03 五金备件仓",
                51000509.0,
                "硅胶板（3mm）",
                "硅胶板",
                "m2",
                "五金机械.默认",
                "五金备件",
                "103/03-03",
                "宁夏湘宁和机电设备有限公司",
                163.716814,
                5.0,
                0.0,
            ],
            ["N02 组织", "", "", "", "", "", "", "", "", "", "", "", ""],
        ],
    )


def build_plain_workbook() -> bytes:
    """通用采购明细风格：编码/名称/数量/单价/单位，年度只能来自文件名。"""
    return build_workbook(
        rows=[
            ["物料编码", "物料名称", "数量", "单价", "单位", "供应商名称"],
            ["51019228", "机封,109-18", 8, 30.5, "套", "测试供应商"],
        ],
    )


class FakeExecuteResult:
    def __init__(self, keys: list[str]) -> None:
        self._keys = keys

    def scalars(self):
        return self

    def all(self):
        return list(self._keys)


def fake_db(existing: list[str] | None = None) -> AsyncMock:
    db = AsyncMock(spec=AsyncSession)
    db.execute = AsyncMock(return_value=FakeExecuteResult(existing or []))
    db.commit = AsyncMock()
    return db


@pytest.mark.anyio
async def test_rules_recognize_stock_report_layout():
    content = build_stock_workbook()
    preview = await importer.preview_price_import(
        fake_db(), content=content, file_name="CUX_收发存报表_2021年.xlsx"
    )
    assert preview.total_records == 2
    sheet = preview.sheets[0]
    assert sheet.recognized_by == "rules"
    assert sheet.year == 2021
    assert sheet.columns["material_code"] == 3
    assert sheet.columns["unit_price"] == 11
    assert sheet.columns["received_quantity"] == 12
    assert sheet.columns["returned_quantity"] == 13
    sample = sheet.samples[0]
    assert sample.material_code == "51000509"
    assert sample.unit_price == "163.716814"
    # 数量 = 采购接收 + 采购退货
    assert sample.quantity == "2"
    assert preview.estimated_new == 2


@pytest.mark.anyio
async def test_rules_recognize_plain_layout_and_filename_year():
    content = build_plain_workbook()
    preview = await importer.preview_price_import(
        fake_db(), content=content, file_name="2024年采购明细.xlsx"
    )
    assert preview.total_records == 1
    sheet = preview.sheets[0]
    assert sheet.year == 2024
    assert sheet.columns["quantity"] == 3
    assert sheet.columns["unit_price"] == 4
    record_sample = sheet.samples[0]
    assert record_sample.material_code == "51019228"
    # 金额 = 数量 × 单价
    assert record_sample.amount == "244.0"


@pytest.mark.anyio
async def test_row_key_matches_production_fingerprint():
    """指纹口径与已入库数据一致：同数据重复导入走冲突更新，不产生重复行。"""
    record = {
        "data_year": 2021,
        "sub_inventory": "C03 五金备件仓",
        "material_code": "51000509",
        "batch_no": "102/12-02",
        "source_row": 5,
    }
    parts = [str(record[f]) for f in importer.ROW_KEY_FIELDS]
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:96]
    assert digest == (
        "198d17110633c127af0125de07009e29c3542d937fe639c6f51b716b4496d9c8"
    )


@pytest.mark.anyio
async def test_ai_fallback_recognizes_unknown_headers():
    content = build_workbook(
        rows=[
            ["料号", "品名", "采购价", "采购量", "供方"],
            ["51019228", "机封", 30.5, 8, "某供应商"],
        ],
    )
    async def fake_chat_json(**kwargs):
        assert kwargs["expected_keys"] == ["header_row", "columns"]
        return {
            "header_row": 1,
            "columns": {
                "material_code": 1,
                "material_name": 2,
                "unit_price": 3,
                "quantity": 4,
                "supplier_name": 5,
            },
        }

    monkeypatch_target = importer.llm_client
    original = monkeypatch_target.chat_json
    monkeypatch_target.chat_json = AsyncMock(side_effect=fake_chat_json)
    try:
        preview = await importer.preview_price_import(
            fake_db(), content=content, file_name="2023年价格.xlsx"
        )
    finally:
        monkeypatch_target.chat_json = original
    assert preview.ai_used is True
    sheet = preview.sheets[0]
    assert sheet.recognized_by == "ai"
    assert sheet.record_count == 1
    assert sheet.columns["unit_price"] == 3


@pytest.mark.anyio
async def test_ai_unavailable_raises_503_with_business_code():
    content = build_workbook(
        rows=[["A", "B"], ["x", "y"]],
    )
    async def raise_config(**kwargs):
        raise importer.LLMConfigError("no config")

    original = importer.llm_client.chat_json
    importer.llm_client.chat_json = AsyncMock(side_effect=raise_config)
    try:
        with pytest.raises(ProcurementOperationError) as excinfo:
            await importer.preview_price_import(
                fake_db(), content=content, file_name="2023年价格.xlsx"
            )
    finally:
        importer.llm_client.chat_json = original
    assert excinfo.value.status == 503
    assert excinfo.value.code is ProcurementErrorCode.PRICE_IMPORT_AI_UNAVAILABLE


@pytest.mark.anyio
async def test_ai_rate_limit_maps_to_429():
    content = build_workbook(
        rows=[["A", "B"], ["x", "y"]],
    )
    async def raise_rate_limit(**kwargs):
        raise importer.LLMRateLimitError("busy")

    original = importer.llm_client.chat_json
    importer.llm_client.chat_json = AsyncMock(side_effect=raise_rate_limit)
    try:
        with pytest.raises(ProcurementOperationError) as excinfo:
            await importer.preview_price_import(
                fake_db(), content=content, file_name="2023年价格.xlsx"
            )
    finally:
        importer.llm_client.chat_json = original
    assert excinfo.value.status == 429


@pytest.mark.anyio
async def test_sheet_without_year_is_kept_for_manual_year():
    """找到表头但识别不到年度时保留工作表，等待用户指定年度后导入。"""
    content = build_plain_workbook()
    preview = await importer.preview_price_import(
        fake_db(), content=content, file_name="采购明细.xlsx"
    )
    sheet = preview.sheets[0]
    assert sheet.year is None
    assert sheet.record_count == 0
    assert sheet.columns["material_code"] == 1

    # 指定年度后可正常导入
    plan = [
        importer.PriceImportSheetPlanItem(
            sheet_name=sheet.sheet_name,
            header_row=sheet.header_row,
            year=2024,
            columns=sheet.columns,
        )
    ]
    db = fake_db()
    result = await importer.import_price_history(
        db, content=content, file_name="采购明细.xlsx", plan=plan
    )
    assert result.inserted == 1
    assert result.updated == 0
    assert result.total_records == 1


@pytest.mark.anyio
async def test_import_marks_existing_rows_as_updates():
    content = build_plain_workbook()
    preview = await importer.preview_price_import(
        fake_db(), content=content, file_name="2024年采购明细.xlsx"
    )
    sheet = preview.sheets[0]
    plan = [
        importer.PriceImportSheetPlanItem(
            sheet_name=sheet.sheet_name,
            header_row=sheet.header_row,
            year=sheet.year,
            columns=sheet.columns,
        )
    ]
    # 第二次导入：row_key 全部已存在 → 全部按覆盖计
    existing_key = hashlib.sha256(
        "|".join(
            [
                "2024",
                "",
                "51019228",
                "",
                "2",
            ]
        ).encode("utf-8")
    ).hexdigest()[:96]
    db = fake_db(existing=[existing_key])
    result = await importer.import_price_history(
        db, content=content, file_name="2024年采购明细.xlsx", plan=plan
    )
    assert result.inserted == 0
    assert result.updated == 1


@pytest.mark.anyio
async def test_invalid_workbook_raises_422():
    with pytest.raises(ProcurementOperationError) as excinfo:
        importer.read_sheets(b"not an excel", ".xls")
    assert excinfo.value.status == 422
