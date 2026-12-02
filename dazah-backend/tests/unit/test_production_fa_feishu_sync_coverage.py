"""FA 发酵放罐 sync coverage。

覆盖 fa_feishu_sync.sync_fermentation 的月份/汇总行跳过分支、主批/子批 created
计数路径（rowcount=0）。全部 mock。
"""
from __future__ import annotations

import importlib
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


@pytest.mark.anyio
async def test_fa_fermentation_skip_rows_and_created() -> Any:
    mod = importlib.import_module("app.modules.production.fa_feishu_sync")
    rows = [
        ["3月", "", "", "", "", "", "", "", "", "", "", "", "", ""],  # 月份分隔行
        ["2026年度放罐统计", "", "", "x", "", "", "", "", "", "", "", "", ""],  # 汇总行
        ["2026-03-05", "FA-EX1", "", "10", "100", "500", "600", "80", "1.2", "", "", "", ""],  # 主批  # noqa: E501
        ["2026.03.06", "FA-EX1", "FA-EX1C", "5", "90", "300", "", "", "", "", "", "", ""],  # 子批  # noqa: E501
        ["2026.03.07", "FA-EX2", "", "8", "", "", "400", "", "", "", "", "", ""],  # 另一个主批  # noqa: E501
        ["", "", "", "", "", "", "", "", "", "", "", "", ""],  # 空行
    ]
    session = AsyncMock()
    result = MagicMock(rowcount=0)  # 走 created 分支
    session.execute.return_value = result
    with patch.object(mod, "read_text_sheet", new=AsyncMock(return_value=rows)):
        out = await mod.sync_fermentation(session, "span", "app", "sec")
    assert out["batches"] >= 2
    assert out["sub_batches"] >= 1
    assert out["created_batches"] >= 2
    assert out["created_subs"] >= 1
    session.commit.assert_not_awaited()
