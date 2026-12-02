"""FA 酸化过滤 飞书同步 coverage。

覆盖 fa_acid_sync.run() 数据主路径（日期/批号/百分比/数值转换、
DELETE+INSERT）。全部 mock，无真实网络/DB。

"""
from __future__ import annotations

import importlib
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest


@pytest.mark.anyio
async def test_fa_acid_run_with_data() -> Any:
    mod = importlib.import_module("app.modules.production.fa_acid_sync")
    rows_input = [
        ["", "FA-EX0", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", ""],  # noqa: E501 数据前空行（非 in_data）→ 跳过
        [
            "3月5日", "FA-EX1", "10", "98", "980", "500", "4.5", "8.8", "200",
            "5.1", "100", "100", "100", "1000", "50", "10", "5", "10", "9",
            "0.95", "8", "60", "2", "1", "0.5", "3", "0.3", "0.2", "0.98", "12",
        ],
        ["2026年3月平均值", "x", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", ""],  # noqa: E501 汇总行 → 跳过
        ["3月", ""],  # 月份分隔行
        ["", ""],  # 空行
        [
            "3月6日", "FA-EX222", "12", "95", "1140", "400", "4.2", "8.5", "220",
            "5.2", "110", "90", "90", "900", "40", "8", "8", "11", "10",
            "0.93", "7", "50", "2", "1.1", "0.4", "2", "0.2", "0.15", "0.9", "10",
        ],
    ]
    session = AsyncMock()
    session.flush = AsyncMock()
    session.commit = AsyncMock()
    with (
        patch.object(mod, "read_text_sheet", new=AsyncMock(return_value=rows_input)),
        patch(
            "app.modules.production.fa_feishu_scheduler._get_fa_spreadsheet_config",
            new=AsyncMock(
                return_value={
                    "spreadsheet_token": "configured-workbook",
                    "app_id": "app-id",
                    "app_secret": "app-secret",
                }
            ),
        ),
    ):
        out = await mod.run(session)
    assert out == {"total_rows": 2, "batches": 2}
    assert session.execute.await_count >= 3  # DELETE + 2 * INSERT
    session.commit.assert_not_awaited()


def test_fa_acid_pure_helpers() -> Any:
    mod = importlib.import_module("app.modules.production.fa_acid_sync")
    assert mod._g(["a", " b "], 1) == "b"
    assert mod._g([], 0) == ""
    assert mod._pd("3月5日").startswith("2026-03-05")
    assert mod._pd("12月31日").startswith("2025-12-31")
    assert mod._pd("noop") is None
    assert mod._n("100") == "100.0"
    assert mod._n("-") == "NULL"
    assert mod._n("#DIV/0!") == "NULL"
    assert mod._n("") == "NULL"
    assert mod._n("abc") == "NULL"
    assert mod._p("-") == "NULL"
    assert mod._p("0.5") == "'50%'"
    assert mod._p("1") == "'1'"
    assert mod._p("abc") == "'abc'"
    assert mod._n("85.5") == "85.5"
