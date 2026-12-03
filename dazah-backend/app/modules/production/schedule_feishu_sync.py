"""多拉菌素排产表飞书同步（sync_target='schedule_excel'）。

业务背景：排产计划此前靠人工上传 Excel；现改由飞书在线表格维护。
本模块把 DR 排产工作表读取为与 Excel 解析等价的快照结构，走
create_archive 同一存档管道（块识别/历史冻结），并支持原件下载。

配置形态与全部飞书同步一致：ProductionFeishuConfig 行
（bitable_app_token=排产电子表格 token，table_id=选定工作表 sheetId），
由通用「飞书同步设置」弹窗（SyncSettingsButton）维护，
经 /feishu/tables/{config_id}/sync 由 sync_config_by_target 路由到本模块。
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from typing import Any

import httpx
from openpyxl import Workbook
from openpyxl.utils import get_column_letter
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.secrets import decrypt_secret
from app.modules.production.production_feishu_models import ProductionFeishuConfig
from app.platform.integrations.feishu.utils import OPEN_API_BASE_URL

logger = logging.getLogger(__name__)

# 产品名 → 存档 product_code（排产存档按产品代码隔离）
PRODUCT_CODES: dict[str, str] = {"多拉菌素": "DR"}

BEIJING_TZ = timezone(timedelta(hours=8))

# 与 schedule_excel_api 的存档原件目录保持一致
_UPLOAD_SUB_DIR = "schedule_excel"
_DEFAULT_COL_WIDTH = 80


class ScheduleFeishuSyncError(RuntimeError):
    """飞书排产同步失败（权限/读取异常），消息可直接展示。"""


def _product_code_for(config: ProductionFeishuConfig) -> str:
    return PRODUCT_CODES.get(config.product_name, config.product_name)


async def _tenant_headers_for(app_id: str, app_secret: str) -> dict[str, str]:
    async with httpx.AsyncClient(timeout=30) as client:
        tr = await client.post(
            f"{OPEN_API_BASE_URL}/auth/v3/tenant_access_token/internal",
            json={"app_id": app_id, "app_secret": app_secret},
        )
        tok = (tr.json() or {}).get("tenant_access_token")
    if not tok:
        raise ScheduleFeishuSyncError("飞书鉴权失败：未能获取 tenant_access_token")
    return {"Authorization": f"Bearer {tok}"}


async def _fetch_schedule_snapshot(
    app_id: str, app_secret: str, spreadsheet_token: str, sheet_id: str
) -> dict[str, Any]:
    """读飞书排产工作表，产出与 Excel 解析等价的快照结构。

    - values 全表读取，空单元格规范化为 ""（与 _serialize_cell(None) 一致）
    - merges 坐标映射为 Excel 解析的 {s:{r,c}, e:{r,c}}（0 基）协议
    - col_widths 飞书 metainfo 不提供列宽，统一回退默认 80
    """
    headers = await _tenant_headers_for(app_id, app_secret)
    async with httpx.AsyncClient(timeout=60) as client:
        meta = await client.get(
            f"{OPEN_API_BASE_URL}/sheets/v2/spreadsheets/{spreadsheet_token}/metainfo",
            headers=headers,
        )
        if meta.status_code != 200:
            detail = (meta.json() or {}).get("msg") or f"HTTP {meta.status_code}"
            raise ScheduleFeishuSyncError(f"读取排产表格失败：{detail}")
        meta_data = (meta.json() or {}).get("data") or {}
        sheets = meta_data.get("sheets") or []
        sheet = next((s for s in sheets if s.get("sheetId") == sheet_id), None)
        if sheet is None:
            titles = "、".join(str(s.get("title")) for s in sheets)
            raise ScheduleFeishuSyncError(
                f"排产表未找到选定的工作表（可选：{titles or '无'}）"
            )

        row_count = int(sheet.get("rowCount") or 0)
        col_count = int(sheet.get("columnCount") or 0)
        if row_count <= 0 or col_count <= 0:
            raise ScheduleFeishuSyncError("排产工作表为空")

        end_col = get_column_letter(col_count)
        vr = await client.get(
            f"{OPEN_API_BASE_URL}/sheets/v2/spreadsheets/{spreadsheet_token}"
            f"/values/{sheet_id}!A1:{end_col}{row_count}",
            params={"valueRenderOption": "ToString"},
            headers=headers,
        )
        if vr.status_code != 200:
            detail = (vr.json() or {}).get("msg") or f"HTTP {vr.status_code}"
            raise ScheduleFeishuSyncError(f"读取排产数据失败：{detail}")
        grid = ((vr.json() or {}).get("data") or {}).get("valueRange") or {}
        raw_rows = grid.get("values") or []

    rows: list[list[str]] = []
    for row in raw_rows:
        normalized = list(row) + [""] * (col_count - len(row))
        rows.append(["" if c is None else str(c) for c in normalized[:col_count]])

    merges = [
        {
            "s": {
                "r": int(m.get("startRowIndex") or 0),
                "c": int(m.get("startColumnIndex") or 0),
            },
            "e": {
                "r": int(m.get("startRowIndex") or 0) + int(m.get("rowCount") or 1) - 1,
                "c": int(m.get("startColumnIndex") or 0)
                + int(m.get("columnCount") or 1)
                - 1,
            },
        }
        for m in (sheet.get("merges") or [])
    ]

    return {
        "sheet_name": str(sheet.get("title") or ""),
        "rows": rows,
        "merges": merges,
        "col_widths": [_DEFAULT_COL_WIDTH] * col_count,
        "row_count": row_count,
        "col_count": col_count,
    }


def export_snapshot_xlsx(snapshot: dict[str, Any]) -> bytes:
    """把快照写成 .xlsx 字节，作为同步存档的“原件”（供历史下载）。"""
    workbook = Workbook()
    worksheet = workbook.active
    if worksheet is None:  # pragma: no cover - 新建工作簿必有活动表
        raise ScheduleFeishuSyncError("无法创建导出工作表")
    worksheet.title = (snapshot.get("sheet_name") or "排产")[:31]
    for row in snapshot.get("rows") or []:
        worksheet.append(list(row))
    for merge in snapshot.get("merges") or []:
        s, e = merge.get("s") or {}, merge.get("e") or {}
        worksheet.merge_cells(
            f"{get_column_letter(s.get('c', 0) + 1)}{s.get('r', 0) + 1}:"
            f"{get_column_letter(e.get('c', 0) + 1)}{e.get('r', 0) + 1}"
        )
    for index, width in enumerate(snapshot.get("col_widths") or [], start=1):
        worksheet.column_dimensions[get_column_letter(index)].width = width or 80
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


async def sync_schedule_excel(
    config: ProductionFeishuConfig, session: AsyncSession
) -> dict[str, Any]:
    """同步入口（sync_config_by_target 路由）：读飞书排产 → 快照 → 存档。

    延迟导入 schedule_excel_service 避免模块级互引；
    走 create_archive 同一管道，块识别/历史冻结逻辑与 Excel 上传一致。
    """
    from app.modules.production import schedule_excel_service

    app_secret = decrypt_secret(config.encrypted_app_secret)
    snapshot = await _fetch_schedule_snapshot(
        config.app_id, app_secret, config.bitable_app_token, config.table_id
    )

    content = export_snapshot_xlsx(snapshot)
    settings = get_settings()
    archive_dir = Path(settings.UPLOAD_DIR) / _UPLOAD_SUB_DIR
    archive_dir.mkdir(parents=True, exist_ok=True)
    object_name = f"feishu-{uuid.uuid4().hex}.xlsx"
    (archive_dir / object_name).write_bytes(content)
    relative_path = f"{_UPLOAD_SUB_DIR}/{object_name}"

    product_code = _product_code_for(config)
    stamp = datetime.now(BEIJING_TZ).strftime("%Y%m%d")
    archive, report = await schedule_excel_service.create_archive(
        session,
        product_code=product_code,
        file_name=f"飞书排产同步_{stamp}.xlsx",
        sheet_name=snapshot["sheet_name"],
        original_path=relative_path,
        rows=snapshot["rows"],
        merges=snapshot["merges"],
        col_widths=snapshot["col_widths"],
        row_count=snapshot["row_count"],
        col_count=snapshot["col_count"],
    )
    logger.info(
        "[排产飞书同步] product=%s sheet=%s archive=%s",
        product_code,
        snapshot["sheet_name"],
        archive.id,
    )
    return {
        "archive_id": str(archive.id),
        "file_name": archive.file_name,
        "sheet": snapshot["sheet_name"],
        "row_count": snapshot["row_count"],
        "merge_report": report,
    }
