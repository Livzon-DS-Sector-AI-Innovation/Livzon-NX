"""飞书电子表格（sheets）读取：供申购单预审等场景拉取行数据。

前提：平台应用需开通"电子表格"只读权限，且被加为目标表协作者。
"""

from __future__ import annotations

import re
from typing import Any

from app.core.exceptions import AppException
from app.platform.integrations.feishu.client import FeishuApiError, FeishuClient

SHEET_LINK_PATTERN = re.compile(r"/sheets/([A-Za-z0-9]+)")
# 合同台账实际列停在税率附近；宽表的空列不读，避免一次拉上百列。
LEDGER_COLUMN_CAP = 20
VALUE_ROW_CHUNK = 400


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
            (values.get("data") or {}).get("valueRange") or {}
        ).get("values") or []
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


def column_letter(count: int) -> str:
    """把 1 起的列数收成 A1 列字母，最多到台账读取上限。"""
    index = min(max(count, 1), LEDGER_COLUMN_CAP)
    letters = ""
    while index:
        index, remainder = divmod(index - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


def _sheet_text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _as_int(value: Any) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def workbook_sheet_records(meta: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    """从已解开 data 包装的 metainfo 里取出标题和可见工作表。"""
    raw_properties = meta.get("properties")
    properties = raw_properties if isinstance(raw_properties, dict) else {}
    title = _sheet_text(properties.get("title") or meta.get("title"))
    raw_sheets = meta.get("sheets")
    if not isinstance(raw_sheets, list):
        return title, []
    visible: list[dict[str, Any]] = []
    for item in raw_sheets:
        if not isinstance(item, dict):
            continue
        if item.get("hidden") or item.get("isHidden") or item.get("is_hidden"):
            continue
        sheet_id = _sheet_text(item.get("sheetId") or item.get("sheet_id"))
        if not sheet_id:
            continue
        grid = item.get("gridProperties") or item.get("grid_properties") or {}
        if not isinstance(grid, dict):
            grid = {}
        visible.append(
            {
                "sheet_id": sheet_id,
                "title": _sheet_text(item.get("title") or item.get("sheet_name"))
                or "工作表",
                "row_count": _as_int(
                    item.get("rowCount")
                    or item.get("row_count")
                    or grid.get("row_count")
                    or grid.get("rowCount")
                ),
                "column_count": _as_int(
                    item.get("columnCount")
                    or item.get("column_count")
                    or grid.get("column_count")
                    or grid.get("columnCount")
                ),
            }
        )
    return title, visible


def normalize_value_grid(payload: dict[str, Any]) -> list[list[str]]:
    """把 values 接口的 data 收成字符串网格。兼容解开包装前后的两种形状。"""
    body = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    if not isinstance(body, dict):
        return []
    value_range = body.get("valueRange")
    if not isinstance(value_range, dict):
        return []
    raw_rows = value_range.get("values") or []
    if not isinstance(raw_rows, list):
        return []
    grid: list[list[str]] = []
    for row in raw_rows:
        if not isinstance(row, list):
            continue
        grid.append([_sheet_text(cell) for cell in row])
    return grid


async def list_workbook_sheets(
    client: FeishuClient,
    *,
    token: str,
) -> tuple[str, list[dict[str, Any]]]:
    """读取工作簿标题和全部可见子表。client.request 返回的是已解开的 data。"""
    meta = await client.request(
        "GET",
        f"/sheets/v2/spreadsheets/{token}/metainfo",
        timeout=30.0,
    )
    return workbook_sheet_records(meta if isinstance(meta, dict) else {})


async def read_sheet_range(
    client: FeishuClient,
    *,
    token: str,
    sheet_id: str,
    cell_range: str,
    timeout: float = 30.0,
    retry: bool = False,
) -> list[list[str]]:
    payload = await client.request(
        "GET",
        f"/sheets/v2/spreadsheets/{token}/values/{sheet_id}!{cell_range}",
        params={
            "valueRenderOption": "ToString",
            "dateTimeRenderOption": "FormattedString",
        },
        timeout=timeout,
        retry=retry,
    )
    return normalize_value_grid(payload if isinstance(payload, dict) else {})


async def read_sheet_rows(
    client: FeishuClient,
    *,
    token: str,
    sheet_id: str,
    row_count: int,
    column_count: int,
) -> list[list[str]]:
    """按行窗口读取一张子表，列数封顶，避免宽表把空列也拉下来。"""
    if row_count <= 0:
        return []
    end_column = column_letter(column_count or LEDGER_COLUMN_CAP)
    rows: list[list[str]] = []
    start = 1
    while start <= row_count:
        end = min(row_count, start + VALUE_ROW_CHUNK - 1)
        chunk = await read_sheet_range(
            client,
            token=token,
            sheet_id=sheet_id,
            cell_range=f"A{start}:{end_column}{end}",
        )
        rows.extend(chunk)
        start = end + 1
    return rows
