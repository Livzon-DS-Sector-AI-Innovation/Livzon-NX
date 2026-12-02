"""五金月计划表格解析：规则识别、取明细行，以及规则认不出时的 AI 兜底。"""

import io
import zipfile
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import openpyxl
import pytest
import xlrd

from app.core.exceptions import AppException
from app.core.llm import (
    LLMConfigError,
    LLMOutputError,
    LLMProviderError,
    LLMRateLimitError,
)
from app.modules.procurement import hardware_plan_parser as parser
from app.modules.procurement.error_contract import (
    ProcurementErrorCode,
    ProcurementOperationError,
)

HEADER = [
    "序号",
    "物料编码",
    "物料描述",
    "规格型号",
    "单位",
    "请购数量",
    "预估\n单价（元）",
    "预估\n总价（元）",
    "用途",
    "材质",
    "品牌",
    "申购部门",
    "备注",
]

# 规则认不出的英文表头，用来走 AI 兜底路径。
AI_ROWS = [
    ["No.", "Part No.", "Description", "Qty", "Requester"],
    [1, 51019228, "Mechanical seal 109-18", 5, "张工 13812345678"],
    [2, 51015801, "Mechanical seal 109-20", "5", "李工"],
    [3, None, "Filter cloth", 2, "王工"],
]
AI_LAYOUT = {
    "header_row": 1,
    "columns": {"material_code": 2, "material_name": 3, "quantity": 4},
}


def _plan_rows() -> list[list[Any]]:
    return [
        ["丽珠集团（宁夏）制药有限公司"],
        ["2026年12月各部门五金申购计划汇总"],
        ["汇总部门：生产管理部"],
        HEADER,
        [
            1,
            51019228,
            "机封,109-18",
            "109-18",
            "套",
            5,
            35,
            175,
            "加药泵更换使用",
            None,
            None,
            "污水处理车间",
            None,
        ],
        [
            2,
            51015801,
            "机封,109-20",
            "109-20",
            "套",
            5,
            45,
            225,
            None,
            None,
            None,
            None,
            "李涛\n18792716042",
        ],
        [
            3,
            None,
            "无缝碳钢管,∅60*5.5mm",
            "∅60*5.5mm",
            "米",
            12,
            60,
            720,
            None,
            None,
            None,
            None,
            None,
        ],
        ["污水处理车间合计", None, None, 945],
        [
            1,
            51015533,
            "恒温磁力搅拌器,HJ-3",
            "HJ-3",
            "台",
            1,
            545,
            545,
            "化验室配试剂",
            None,
            None,
            "101二车间",
            "张成娟\n18195569593",
        ],
        [
            2,
            "—",
            "插线板28孔,5M",
            "公牛 GN-610",
            "个",
            2,
            90,
            180,
            "办公室改造",
            None,
            None,
            "101二车间",
            None,
        ],
        ["101二车间合计", None, None, 725],
        ["总计（元）", None, None, 1670],
        [
            "总经理：",
            "常务副总经理：",
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            "部门负责人：",
            "统计人：",
        ],
    ]


PLAN_MERGES = {
    "五金": ["A1:M1", "A2:M2", "I5:I6", "L5:L7", "A8:C8", "D8:M8", "A11:C11", "D11:M11"]
}


def _xlsx(
    sheets: dict[str, list[list[Any]]], merges: dict[str, list[str]] | None = None
) -> bytes:
    workbook = openpyxl.Workbook()
    workbook.remove(workbook.active)
    for title, rows in sheets.items():
        worksheet = workbook.create_sheet(title)
        for row in rows:
            worksheet.append(row)
        for reference in (merges or {}).get(title, []):
            worksheet.merge_cells(reference)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _use_llm(
    monkeypatch: pytest.MonkeyPatch,
    *,
    result: Any = None,
    error: Exception | None = None,
) -> SimpleNamespace:
    fake = SimpleNamespace(chat_json=AsyncMock(return_value=result, side_effect=error))
    monkeypatch.setattr(parser, "llm_client", fake)
    return fake


# ── 规则识别 ──────────────────────────────────────────────


async def test_parses_standard_plan_with_rules_and_expands_merged_cells() -> None:
    table = await parser.parse_hardware_plan(
        _xlsx({"五金": _plan_rows()}, PLAN_MERGES), extension=".xlsx"
    )

    assert table.recognized_by == "rule"
    assert table.sheet_name == "五金"
    assert table.title == "2026年12月各部门五金申购计划汇总"
    assert table.period == "2026-12"
    # 列标题在第 4 行（1 起），导出回填时按这个行号写表头
    assert table.header_row == 4
    assert [(column.key, column.index, column.title) for column in table.columns] == [
        ("c1", 0, "序号"),
        ("c2", 1, "物料编码"),
        ("c3", 2, "物料描述"),
        ("c4", 3, "规格型号"),
        ("c5", 4, "单位"),
        ("c6", 5, "请购数量"),
        ("c7", 6, "预估单价（元）"),
        ("c8", 7, "预估总价（元）"),
        ("c9", 8, "用途"),
        ("c10", 9, "材质"),
        ("c11", 10, "品牌"),
        ("c12", 11, "申购部门"),
        ("c13", 12, "备注"),
    ]
    # 标题行、合计行、总计行、签字行都不是明细
    assert [item.row_number for item in table.items] == [5, 6, 7, 9, 10]
    first = table.items[0]
    assert first.material_code == "51019228"
    assert first.material_name == "机封,109-18"
    assert first.spec == "109-18"
    assert first.quantity == Decimal(5)
    assert first.cells["c6"] == "5"
    assert first.cells["c8"] == "175"
    assert first.cells["c12"] == "污水处理车间"
    # 合并单元格按合并范围展开：用途 I5:I6、申购部门 L5:L7
    assert table.items[1].cells["c9"] == "加药泵更换使用"
    assert table.items[1].cells["c12"] == "污水处理车间"
    assert table.items[1].cells["c13"] == "李涛\n18792716042"
    # 第 7 行不在用途的合并范围内，保持空白
    assert table.items[2].cells["c9"] == ""
    assert table.items[2].cells["c12"] == "污水处理车间"
    # 没有编码的行同样是明细；"—" 是占位，不是编码
    assert table.items[2].material_code == ""
    assert table.items[2].material_name == "无缝碳钢管,∅60*5.5mm"
    assert table.items[4].material_code == ""
    assert table.items[4].spec == "公牛 GN-610"


async def test_rules_never_call_the_model(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _use_llm(
        monkeypatch, error=AssertionError("standard layout must not use the LLM")
    )

    table = await parser.parse_hardware_plan(
        _xlsx({"五金": _plan_rows()}, PLAN_MERGES), extension=".xlsx"
    )

    assert table.recognized_by == "rule"
    fake.chat_json.assert_not_awaited()


async def test_fills_blank_department_from_previous_row() -> None:
    rows = [
        ["物料编码", "物料名称", "数量", "部门"],
        [1, "A", 2, "一车间"],
        [2, "B", 3, None],
        [3, "C", 4, "二车间"],
        [4, "D", 5, None],
    ]

    table = await parser.parse_hardware_plan(_xlsx({"Sheet1": rows}), extension=".xlsx")

    assert table.title == ""
    assert table.period is None
    assert [item.cells["c4"] for item in table.items] == [
        "一车间",
        "一车间",
        "二车间",
        "二车间",
    ]


async def test_accepts_synonyms_reordered_columns_and_skips_stock_quantity() -> None:
    rows = [
        ["名称", "库存数量", "数量", "编码", "部门"],
        ["垫片", 3, "10", 51000001, "一车间"],
    ]

    table = await parser.parse_hardware_plan(_xlsx({"Sheet1": rows}), extension=".xlsx")

    assert table.recognized_by == "rule"
    item = table.items[0]
    # 数量列是「数量」而不是「库存数量」
    assert item.quantity == Decimal(10)
    assert item.material_code == "51000001"
    assert item.material_name == "垫片"


async def test_skips_cover_sheet_and_reads_the_plan_sheet() -> None:
    sheets = {
        "填报说明": [["五金计划填报说明"], ["1. 按车间填写"]],
        "计划": _plan_rows(),
    }

    table = await parser.parse_hardware_plan(_xlsx(sheets), extension=".xlsx")

    assert table.sheet_name == "计划"
    assert len(table.items) == 5


async def test_repeated_header_row_inside_data_is_not_an_item() -> None:
    rows = [
        ["物料编码", "物料名称", "数量"],
        [51000001, "垫片", 1],
        ["物料编码", "物料名称", "数量"],
        [51000002, "螺栓", 2],
    ]

    table = await parser.parse_hardware_plan(_xlsx({"Sheet1": rows}), extension=".xlsx")

    assert [item.material_code for item in table.items] == ["51000001", "51000002"]


async def test_reads_legacy_xls_with_merged_cells_and_dates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    values = [
        ["物料编码", "物料描述", "数量", "部门", "日期"],
        [5101.0, "垫片", 3.0, "一车间", 46000.0],
        [5102.0, "螺栓", 4.0, None, 46001.0],
    ]
    text, number, date = xlrd.XL_CELL_TEXT, xlrd.XL_CELL_NUMBER, xlrd.XL_CELL_DATE
    types = [
        [text] * 4 + [text],
        [number] * 3 + [text, date],
        [number] * 3 + [text, date],
    ]
    sheet = SimpleNamespace(
        name="计划",
        nrows=3,
        merged_cells=[(1, 3, 3, 4)],
        row_values=lambda row: values[row],
        row_types=lambda row: types[row],
    )
    monkeypatch.setattr(
        xlrd,
        "open_workbook",
        lambda file_contents: SimpleNamespace(
            datemode=0, sheets=lambda: [sheet]
        ),
    )

    table = await parser.parse_hardware_plan(b"legacy", extension=".xls")

    assert table.sheet_name == "计划"
    assert table.recognized_by == "rule"
    assert [item.material_code for item in table.items] == ["5101", "5102"]
    # 合并区域 D2:D3 展开到第 3 行
    assert table.items[1].cells["c4"] == "一车间"
    assert table.items[0].cells["c5"] == xlrd.xldate_as_datetime(46000.0, 0).strftime(
        "%Y-%m-%d"
    )


async def test_unreadable_workbook_is_an_invalid_table_error() -> None:
    with pytest.raises(ProcurementOperationError) as excinfo:
        await parser.parse_hardware_plan(b"not a workbook", extension=".xlsx")

    assert excinfo.value.status == 422
    assert excinfo.value.code is ProcurementErrorCode.INVALID_TABLE


async def test_unsupported_extension_is_rejected() -> None:
    with pytest.raises(ProcurementOperationError) as excinfo:
        await parser.parse_hardware_plan(b"a,b", extension=".csv")

    assert excinfo.value.status == 400
    assert excinfo.value.code is ProcurementErrorCode.INVALID_TABLE


async def test_workbook_without_rows_reports_no_items() -> None:
    with pytest.raises(ProcurementOperationError) as excinfo:
        await parser.parse_hardware_plan(_xlsx({"空表": []}), extension=".xlsx")

    assert excinfo.value.status == 422
    assert excinfo.value.code is ProcurementErrorCode.HARDWARE_PLAN_UNRECOGNIZED
    assert str(excinfo.value) == parser.EMPTY_PLAN_MESSAGE


# ── AI 兜底 ───────────────────────────────────────────────


async def test_ai_only_maps_columns_and_program_reads_cells(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _use_llm(monkeypatch, result=AI_LAYOUT)

    table = await parser.parse_hardware_plan(
        _xlsx({"Plan": AI_ROWS}), extension=".xlsx"
    )

    assert table.recognized_by == "ai"
    assert table.sheet_name == "Plan"
    assert [item.row_number for item in table.items] == [2, 3, 4]
    assert table.items[0].material_code == "51019228"
    assert table.items[0].material_name == "Mechanical seal 109-18"
    assert table.items[0].quantity == Decimal(5)
    assert table.items[1].quantity == Decimal(5)
    assert table.items[2].material_code == ""
    assert [column.title for column in table.columns] == [
        "No.",
        "Part No.",
        "Description",
        "Qty",
        "Requester",
    ]

    call = fake.chat_json.await_args
    assert call.kwargs["expected_keys"] == ["header_row", "columns"]
    assert call.kwargs["temperature"] == 0.0
    assert call.kwargs["timeout"] == parser.AI_TIMEOUT_SECONDS
    prompt = call.kwargs["messages"][1]["content"]
    assert (
        "R1 | C1=No. | C2=Part No. | C3=Description | C4=Qty | C5=Requester"
        in prompt
    )
    # 手机号等长数字串打码
    assert "13812345678" not in prompt
    assert "***********" in prompt


@pytest.mark.parametrize(
    "layout",
    [
        {"header_row": 99, "columns": AI_LAYOUT["columns"]},  # 行号越界
        {"header_row": 1, "columns": {"material_name": 3, "quantity": 0}},  # 列号越界
        # 两个字段指向同一列
        {"header_row": 1, "columns": {"material_name": 3, "quantity": 3}},
        {"header_row": "abc", "columns": AI_LAYOUT["columns"]},  # 行号不是整数
        {"header_row": True, "columns": AI_LAYOUT["columns"]},  # 布尔值不是行号
        {"header_row": 1, "columns": [3, 4]},  # 结构不对
        {"header_row": 1},  # 缺少列映射
    ],
)
async def test_ai_layout_failing_validation_is_rejected(
    monkeypatch: pytest.MonkeyPatch, layout: dict[str, Any]
) -> None:
    _use_llm(monkeypatch, result=layout)

    with pytest.raises(ProcurementOperationError) as excinfo:
        await parser.parse_hardware_plan(
            _xlsx({"Plan": AI_ROWS}), extension=".xlsx"
        )

    # AI 没给出可用列位 = 这张表识别不了，按无法识别处理而不是让用户重试
    assert excinfo.value.status == 422
    assert excinfo.value.code is ProcurementErrorCode.HARDWARE_PLAN_UNRECOGNIZED


@pytest.mark.parametrize(
    "columns",
    [
        {"material_name": 3, "quantity": None},  # 缺少数量列
        {"material_name": 3, "quantity": 5},  # 数量列其实是文本列
    ],
)
async def test_ai_layout_without_usable_quantity_is_unrecognized(
    monkeypatch: pytest.MonkeyPatch, columns: dict[str, Any]
) -> None:
    _use_llm(monkeypatch, result={"header_row": 1, "columns": columns})

    with pytest.raises(ProcurementOperationError) as excinfo:
        await parser.parse_hardware_plan(
            _xlsx({"Plan": AI_ROWS}), extension=".xlsx"
        )

    assert excinfo.value.status == 422
    assert excinfo.value.code is ProcurementErrorCode.HARDWARE_PLAN_UNRECOGNIZED


async def test_ai_mapping_without_data_rows_is_unrecognized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_llm(monkeypatch, result=AI_LAYOUT)

    with pytest.raises(ProcurementOperationError) as excinfo:
        await parser.parse_hardware_plan(
            _xlsx({"Plan": AI_ROWS[:1]}), extension=".xlsx"
        )

    assert excinfo.value.code is ProcurementErrorCode.HARDWARE_PLAN_UNRECOGNIZED


@pytest.mark.parametrize(
    ("error", "expected_status", "expected_code"),
    [
        (LLMRateLimitError("busy"), 429, None),
        (
            LLMConfigError("no config"),
            503,
            ProcurementErrorCode.HARDWARE_PLAN_AI_UNAVAILABLE,
        ),
        # 模型输出不是可用的 JSON：同样按无法识别处理
        (
            LLMOutputError("bad output"),
            422,
            ProcurementErrorCode.HARDWARE_PLAN_UNRECOGNIZED,
        ),
        (LLMProviderError("timeout", status_code=504), 504, None),
        (LLMProviderError("down"), 502, None),
    ],
)
async def test_ai_failures_become_clear_errors(
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    expected_status: int,
    expected_code: ProcurementErrorCode | None,
) -> None:
    _use_llm(monkeypatch, error=error)

    with pytest.raises((AppException, ProcurementOperationError)) as excinfo:
        await parser.parse_hardware_plan(
            _xlsx({"Plan": AI_ROWS}), extension=".xlsx"
        )

    raised = excinfo.value
    if isinstance(raised, ProcurementOperationError):
        assert (raised.status, raised.code) == (expected_status, expected_code)
    else:
        assert (raised.status_code, expected_code) == (expected_status, None)


# ── 审核补充：非明细判定、上限与输入防护 ──────────────────


async def test_keeps_materials_whose_name_contains_signature_like_words() -> None:
    """「签字笔」是常见物料，不能因为含「签字」被当成签字行丢掉。"""
    rows = [
        ["物料编码", "物料名称", "数量", "备注"],
        [51000001, "签字笔,0.5mm黑色", 20, "办公用"],
        [51000002, "统计标签,50mm", 5, "审核用"],
        [51000003, "批准书夹", 1, None],
        [51000004, "总监办公桌", 1, None],
    ]

    table = await parser.parse_hardware_plan(_xlsx({"Sheet1": rows}), extension=".xlsx")

    assert [item.material_code for item in table.items] == [
        "51000001",
        "51000002",
        "51000003",
        "51000004",
    ]


async def test_skips_total_rows_and_label_cells_inside_item_columns() -> None:
    rows = [
        ["物料编码", "物料名称", "数量"],
        [51000001, "垫片", 2],
        [None, "一车间 合计", 2],
        [None, "总计（元）", 400],
        [None, "小计", 2],
        [None, "审核：", None],
        [None, "部门负责人：张三", None],
        [51000002, "螺栓", 3],
    ]

    table = await parser.parse_hardware_plan(_xlsx({"Sheet1": rows}), extension=".xlsx")

    assert [item.material_code for item in table.items] == ["51000001", "51000002"]


async def test_does_not_mistake_other_code_columns_for_material_code() -> None:
    rows = [
        ["名称", "数量", "部门编号", "车间代码", "申请单编号"],
        ["垫片", 3, "D01", "W101", "SQ-001"],
    ]

    table = await parser.parse_hardware_plan(_xlsx({"Sheet1": rows}), extension=".xlsx")

    # 名称和数量认得出，走规则；没有把别的编号当成物料编码
    assert table.recognized_by == "rule"
    assert table.items[0].material_code == ""
    assert table.items[0].material_name == "垫片"


async def test_reports_error_instead_of_truncating_when_rows_exceed_the_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(parser, "MAX_PLAN_ROWS", 3)
    rows = [["物料编码", "物料名称", "数量"]] + [
        [51000000 + index, f"物料{index}", 1] for index in range(5)
    ]

    with pytest.raises(ProcurementOperationError) as excinfo:
        await parser.parse_hardware_plan(_xlsx({"Sheet1": rows}), extension=".xlsx")

    # 按文件过大处理：不悄悄只核对前面几行
    assert (excinfo.value.status, excinfo.value.code) == (413, None)


async def test_rejects_workbooks_that_decompress_beyond_the_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(parser, "MAX_UNCOMPRESSED_BYTES", 1024)

    with pytest.raises(ProcurementOperationError) as excinfo:
        await parser.parse_hardware_plan(
            _xlsx({"五金": _plan_rows()}, PLAN_MERGES), extension=".xlsx"
        )

    assert (excinfo.value.status, excinfo.value.code) == (413, None)


def test_reads_at_most_the_first_sheets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(parser, "MAX_PLAN_SHEETS", 2)
    sheets = {
        f"S{index}": [["物料编码", "物料名称", "数量"], [index, "A", 1]]
        for index in range(4)
    }

    parsed = parser._read_sheets(_xlsx(sheets), ".xlsx")

    assert [sheet.name for sheet in parsed] == ["S0", "S1"]


async def test_ai_accepts_column_letters_and_numeric_strings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_llm(
        monkeypatch,
        # 行号和列号都可能以字符串形式返回
        result={
            "header_row": "1",
            "columns": {"material_code": "B", "material_name": "C", "quantity": "4"},
        },
    )

    table = await parser.parse_hardware_plan(
        _xlsx({"Plan": AI_ROWS}), extension=".xlsx"
    )

    assert table.recognized_by == "ai"
    assert table.items[0].material_code == "51019228"
    assert table.items[0].quantity == Decimal(5)


async def test_ai_code_column_that_yields_no_codes_is_unrecognized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # AI 把申请人列当成了编码列：读不出编码，不能拿它去核对库存
    _use_llm(
        monkeypatch,
        result={
            "header_row": 1,
            "columns": {"material_code": 5, "material_name": 3, "quantity": 4},
        },
    )

    with pytest.raises(ProcurementOperationError) as excinfo:
        await parser.parse_hardware_plan(
            _xlsx({"Plan": AI_ROWS}), extension=".xlsx"
        )

    assert excinfo.value.code is ProcurementErrorCode.HARDWARE_PLAN_UNRECOGNIZED


@pytest.mark.parametrize(
    "number",
    [
        # 超出发给 AI 的列范围
        {"material_code": 26, "material_name": 3, "quantity": 4},
        {"material_code": True, "material_name": 3, "quantity": 4},
        {"material_code": "3 个", "material_name": 3, "quantity": 4},
    ],
)
async def test_ai_column_values_that_are_not_usable_are_rejected(
    monkeypatch: pytest.MonkeyPatch, number: dict[str, Any]
) -> None:
    _use_llm(monkeypatch, result={"header_row": 1, "columns": number})

    with pytest.raises(ProcurementOperationError) as excinfo:
        await parser.parse_hardware_plan(
            _xlsx({"Plan": AI_ROWS}), extension=".xlsx"
        )

    assert excinfo.value.code is ProcurementErrorCode.HARDWARE_PLAN_UNRECOGNIZED


# ── 单元格与 AI 数值的边界处理 ────────────────────────────


def test_cell_helpers_handle_edge_values() -> None:
    assert parser._display_text(True) == "是"
    assert parser._display_text(False) == "否"
    assert parser._display_text(date(2026, 12, 1)) == "2026-12-01"
    assert parser._display_text(0.1 + 0.2) == "0.3"
    assert parser._display_text("  文本 \n") == "文本"
    # 列标题压成单行：汉字之间不留空格，英文单词之间留一个空格
    assert parser._collapse("   ") == ""
    assert parser._collapse("预估\n单价（元）") == "预估单价（元）"
    assert parser._collapse("Part  No.") == "Part No."
    # 编码：数字/文本的 .0 结尾、内部空白、全角字符都归一
    assert parser._normalize_code(51019228.0) == "51019228"
    assert parser._normalize_code("51019228.0") == "51019228"
    assert parser._normalize_code(" 51 019 228 ") == "51019228"
    assert parser._normalize_code("ＢＯ５１１") == "BO511"
    assert parser._normalize_code("总经理：") == ""
    assert parser._normalize_code("—") == ""
    assert parser._parse_quantity("1,200.5") == Decimal("1200.5")
    assert parser._parse_quantity("abc") is None
    assert parser._parse_quantity("NaN") is None


def test_llm_numbers_accept_digits_strings_and_column_letters() -> None:
    assert parser._llm_row_number(3) == 3
    assert parser._llm_row_number(" 12 ") == 12
    assert parser._llm_row_number("第三行") is None
    assert parser._llm_column_number(4) == 4
    assert parser._llm_column_number("04") == 4
    assert parser._llm_column_number(" B ") == 2
    assert parser._llm_column_number("AA") == 27
    assert parser._llm_column_number("B3") is None


def test_prompt_text_skips_blank_rows_and_caps_the_sample() -> None:
    rows = [[None, None]] + [[f"r{index}", index] for index in range(30)]
    sheet = parser._Sheet(name="Plan", rows=rows)

    prompt, covered = parser._prompt_text(sheet)

    lines = prompt.splitlines()
    assert len(lines) == parser.AI_SAMPLE_ROWS
    # 空白行不占发送行数，编号仍是它在表里的行号
    assert lines[0] == "R2 | C1=r0 | C2=0"
    assert covered == 26


async def test_ai_fallback_on_a_sheet_without_any_text_reports_no_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _use_llm(monkeypatch, result=AI_LAYOUT)

    with pytest.raises(ProcurementOperationError) as excinfo:
        await parser._parse_with_llm([parser._Sheet(name="Plan", rows=[[None]])])

    assert str(excinfo.value) == parser.EMPTY_PLAN_MESSAGE
    fake.chat_json.assert_not_awaited()


def test_merged_ranges_are_read_and_out_of_table_ranges_are_ignored() -> None:
    content = _xlsx({"S": [[1, 2]]}, {"S": ["A1:B1"]})
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        assert parser._xlsx_merged_ranges(archive, 0) == [(0, 0, 0, 1)]
        # 没有第 2 个工作表
        assert parser._xlsx_merged_ranges(archive, 5) == []
    # 合并区域落在表外：忽略，不改动任何单元格
    rows = parser._expand_merged_ranges([[1]], [(5, 0, 5, 0), (0, 99, 0, 99)])
    assert rows == [[1]]


def test_unreadable_merge_references_are_skipped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken_boundaries(reference: str) -> tuple[object, ...]:
        if "A2" in reference:
            raise ValueError("bad reference")
        return (None, 2, 2, 2)

    monkeypatch.setattr(parser, "range_boundaries", broken_boundaries)
    content = _xlsx({"S": [[1, 2]]}, {"S": ["A1:B1", "A2:B2"]})
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        assert parser._xlsx_merged_ranges(archive, 0) == []


def test_unparsable_xls_dates_keep_the_raw_value() -> None:
    assert parser._xls_date("not a date", 0) == "not a date"
