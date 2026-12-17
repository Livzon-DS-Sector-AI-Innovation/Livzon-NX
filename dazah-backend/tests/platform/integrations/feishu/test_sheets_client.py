"""飞书电子表格读取封装：链接解析、网格转换。"""

import asyncio

import pytest

from app.core.exceptions import AppException
from app.platform.integrations.feishu.sheets import (
    column_letter,
    normalize_value_grid,
    parse_sheet_token,
    read_sheet_grid,
    workbook_sheet_records,
)


def test_parse_sheet_token_from_link():
    assert (
        parse_sheet_token("https://example.feishu.cn/sheets/IowAbCdEfGh?sheet=abc")
        == "IowAbCdEfGh"
    )


def test_parse_sheet_token_rejects_non_sheet_links():
    with pytest.raises(AppException) as excinfo:
        parse_sheet_token("https://example.feishu.cn/base/AbCdEfGh")
    assert "飞书电子表格链接" in str(excinfo.value)


class _FakeClient:
    """最小 FeishuClient 替身：按路径返回预置响应。"""

    def __init__(self, responses: dict[str, dict]) -> None:
        self.responses = responses
        self.calls: list[str] = []

    async def request(
        self, method, path, *, json=None, params=None, timeout=None, retry=True
    ):
        self.calls.append(path)
        return self.responses[path]


def test_read_sheet_grid_returns_text_grid():
    token = "IowAbCdEfGh"
    client = _FakeClient(
        {
            f"/sheets/v3/spreadsheets/{token}": {
                "data": {
                    "title": "五金申购单",
                    "sheets": [{"sheet_id": "S1", "title": "Sheet1"}],
                }
            },
            f"/sheets/v2/spreadsheets/{token}/values/S1": {
                "data": {
                    "valueRange": {
                        "values": [
                            ["物料编码", "物料名称", None],
                            ["51012345", "不锈钢球阀", None],
                        ]
                    }
                }
            },
        }
    )
    title, sheet_title, grid = asyncio.run(
        read_sheet_grid(client, link=f"https://example.feishu.cn/sheets/{token}")
    )
    assert title == "五金申购单"
    assert sheet_title == "Sheet1"
    assert grid[0][0] == "物料编码"
    assert grid[0][2] == ""  # None 单元格转空串
    assert grid[1][0] == "51012345"
    # 两次请求：元数据 + 值区域
    assert len(client.calls) == 2
    assert any("/sheets/v3/spreadsheets/" in call for call in client.calls)
    assert any("/values/S1" in call for call in client.calls)


def test_read_sheet_grid_empty_values_raises_friendly_error():
    token = "IowAbCdEfGh"
    client = _FakeClient(
        {
            f"/sheets/v3/spreadsheets/{token}": {
                "data": {
                    "title": "空表",
                    "sheets": [{"sheet_id": "S1", "title": "Sheet1"}],
                }
            },
            f"/sheets/v2/spreadsheets/{token}/values/S1": {
                "data": {"valueRange": None}
            },
        }
    )
    with pytest.raises(AppException) as excinfo:
        asyncio.run(
            read_sheet_grid(client, link=f"https://example.feishu.cn/sheets/{token}")
        )
    assert "飞书表格为空" in str(excinfo.value)


def test_column_letter_caps_wide_ledgers():
    assert column_letter(1) == "A"
    assert column_letter(16) == "P"
    assert column_letter(200) == "T"


def test_workbook_sheet_records_skip_hidden_sheets():
    title, sheets = workbook_sheet_records(
        {
            "properties": {"title": "采购合同登记表"},
            "sheets": [
                {"sheetId": "hidden", "title": "隐藏", "hidden": True, "rowCount": 3},
                {
                    "sheetId": "s1",
                    "title": "2024年至今",
                    "rowCount": 20,
                    "columnCount": 9,
                },
                "skip",
            ],
        }
    )
    assert title == "采购合同登记表"
    assert sheets == [
        {
            "sheet_id": "s1",
            "title": "2024年至今",
            "row_count": 20,
            "column_count": 9,
        }
    ]


def test_normalize_value_grid_turns_cells_into_text():
    assert normalize_value_grid(
        {"valueRange": {"values": [["合同名称", None], "bad-row"]}}
    ) == [["合同名称", ""]]
