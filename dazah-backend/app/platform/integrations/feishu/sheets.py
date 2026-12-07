"""飞书电子表格（sheets）读取：供申购单预审等场景拉取行数据。

前提：平台应用需开通"电子表格"只读权限，且被加为目标表协作者。
"""

from __future__ import annotations

import re
from typing import Any

from app.core.exceptions import AppException
from app.platform.integrations.feishu.client import FeishuApiError, FeishuClient

SHEET_LINK_PATTERN = re.compile(r"/sheets/([A-Za-z0-9]+)")


def parse_sheet_token(link: str) -> str:
    """从飞书电子表格链接中解析 spreadsheet token。"""
    match = SHEET_LINK_PATTERN.search(link.strip())
    if not match:
        raise AppException(
            status_code=422,
            message="无法识别飞书电子表格链接，请粘贴形如 …/sheets/XXXXXXXX 的链接",
        )
    return match.group(1)


def _friendly_error(exc: Exception) -> AppException:
    return AppException(
        status_code=422,
        message=(
            "无法读取飞书表格：请确认链接正确，且平台应用"
            "已被加为该表协作者（查看权限），"
            "并已开通电子表格读取权限"
        ),
    )


async def read_sheet_grid(
    client: FeishuClient,
    *,
    link: str,
) -> tuple[str, str, list[list[str]]]:
    """读取飞书电子表格：返回 (表格名, 工作表名, 二维文本网格)。

    取第一个可见工作表的已用区域，单元格统一转字符串（None→空串）。
    """
    token = parse_sheet_token(link)
    try:
        meta = await client.request(
            "GET", f"/sheets/v3/spreadsheets/{token}", timeout=30.0
        )
        sheet_meta = ((meta.get("data") or {}).get("sheets") or [{}])[0]
        sheet_id = str(sheet_meta.get("sheet_id") or "")
        sheet_title = str(sheet_meta.get("title") or "工作表")
        spreadsheet_title = str((meta.get("data") or {}).get("title") or token)
        if not sheet_id:
            raise AppException(status_code=422, message="飞书表格中没有可用工作表")
        values = await client.request(
            "GET",
            f"/sheets/v2/spreadsheets/{token}/values/{sheet_id}",
            params={
                "valueRenderOption": "ToString",
                "dateTimeRenderOption": "FormattedString",
            },
            timeout=60.0,
        )
        grid_raw: list[list[Any]] = (
            ((values.get("data") or {}).get("valueRange") or {}).get("values") or []
        )
        grid = [
            [("" if cell is None else str(cell)).strip() for cell in row]
            for row in grid_raw
        ]
        if not grid:
            raise AppException(
                status_code=422,
                message="飞书表格为空，没有可预审的数据",
            )
        return spreadsheet_title, sheet_title, grid
    except FeishuApiError as exc:
        raise _friendly_error(exc) from exc
    except AppException:
        raise
    except Exception as exc:  # noqa: BLE001 - 网络/权限类错误统一转友好提示
        raise _friendly_error(exc) from exc
