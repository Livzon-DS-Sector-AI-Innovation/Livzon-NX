"""生产排产表飞书同步（sync_target='schedule_excel'）。

业务背景：排产计划此前靠人工上传 Excel；现改由飞书在线表格维护。
本模块把各产品的排产工作表读取为与 Excel 解析等价的快照结构，走
create_archive 同一存档管道（块识别/历史冻结），下载使用飞书导出的整份 Excel。

配置形态与全部飞书同步一致：ProductionFeishuConfig 行
（bitable_app_token=排产电子表格 token，table_id=选定工作表 sheetId），
由通用「飞书同步设置」弹窗（SyncSettingsButton）维护，
经 /feishu/tables/{config_id}/sync 由 sync_config_by_target 路由到本模块。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import quote
from zipfile import BadZipFile, ZipFile

import httpx
from openpyxl import Workbook
from openpyxl.utils import get_column_letter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.core.config import get_settings
from app.core.secrets import decrypt_secret
from app.modules.production.overview_visibility import PRODUCT_NAMES
from app.modules.production.production_feishu_models import ProductionFeishuConfig
from app.modules.production.schedule_excel_models import ScheduleExcelArchive
from app.platform.integrations.feishu.utils import OPEN_API_BASE_URL

logger = logging.getLogger(__name__)

SCHEDULE_SYNC_TARGET = "schedule_excel"
# 与排产计划页的产品范围一致，兼容已用产品代码保存的同步配置。
PRODUCT_CODES = {
    product: code
    for code, name in PRODUCT_NAMES.items()
    if code != "FL"
    for product in (name, code)
}

BEIJING_TZ = timezone(timedelta(hours=8))

# 与 schedule_excel_api 的存档原件目录保持一致
_UPLOAD_SUB_DIR = "schedule_excel"
_DEFAULT_COL_WIDTH = 80
_EXPORT_TASK_URL = f"{OPEN_API_BASE_URL}/drive/v1/export_tasks"
_EXPORT_TIMEOUT_SECONDS = 45
_EXPORT_POLL_SECONDS = 1
_MAX_EXPORT_BYTES = 32 * 1024 * 1024


class ScheduleFeishuSyncError(RuntimeError):
    """飞书排产同步失败（权限/读取异常），消息可直接展示。"""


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
    spreadsheet_token: str, sheet_id: str, headers: dict[str, str]
) -> dict[str, Any]:
    """读飞书排产工作表，产出与 Excel 解析等价的快照结构。

    - values 全表读取，空单元格规范化为 ""（与 _serialize_cell(None) 一致）
    - merges 坐标映射为 Excel 解析的 {s:{r,c}, e:{r,c}}（0 基）协议
    - col_widths 飞书 metainfo 不提供列宽，统一回退默认 80
    """
    async with httpx.AsyncClient(timeout=60) as client:
        meta = await client.get(
            f"{OPEN_API_BASE_URL}/sheets/v2/spreadsheets/{spreadsheet_token}/metainfo",
            headers=headers,
        )
        if meta.status_code != 200:
            detail = (meta.json() or {}).get("msg") or f"HTTP {meta.status_code}"
            raise ScheduleFeishuSyncError(f"读取排产表格失败：{detail}")
        if meta.json().get("code", 0) != 0:
            raise ScheduleFeishuSyncError("读取排产表格失败")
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
        if vr.json().get("code", 0) != 0:
            raise ScheduleFeishuSyncError("读取排产数据失败")
        grid = ((vr.json() or {}).get("data") or {}).get("valueRange") or {}
        raw_rows = grid.get("values") or []
        if (
            not isinstance(raw_rows, list)
            or len(raw_rows) > row_count
            or any(
                not isinstance(row, list) or len(row) > col_count for row in raw_rows
            )
        ):
            raise ScheduleFeishuSyncError("排产行列与工作表范围不一致")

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


def _export_response_data(response: httpx.Response, operation: str) -> dict[str, Any]:
    try:
        payload = response.json()
    except ValueError:
        payload = None
    code = payload.get("code") if isinstance(payload, dict) else None
    if code == 99991672:
        raise ScheduleFeishuSyncError("飞书应用未开通导出云文档权限（99991672）")
    if response.status_code == 403 or code == 1069902:
        raise ScheduleFeishuSyncError("飞书应用没有工作簿导出权限")
    if response.status_code != 200 or code != 0:
        details = f"HTTP {response.status_code}"
        if type(code) is int:
            details += f"，飞书错误码 {code}"
        raise ScheduleFeishuSyncError(f"飞书{operation}失败（{details}）")
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        raise ScheduleFeishuSyncError(f"飞书{operation}响应格式异常")
    return data


async def _download_feishu_workbook(
    spreadsheet_token: str, headers: dict[str, str]
) -> bytes:
    """下载飞书生成的整份工作簿，保留文件字节。"""
    try:
        async with (
            asyncio.timeout(_EXPORT_TIMEOUT_SECONDS),
            httpx.AsyncClient(headers=headers, timeout=15) as client,
        ):
            task = _export_response_data(
                await client.post(
                    _EXPORT_TASK_URL,
                    json={
                        "token": spreadsheet_token,
                        "type": "sheet",
                        "file_extension": "xlsx",
                    },
                ),
                "创建导出任务",
            )
            ticket = task.get("ticket")
            if not isinstance(ticket, str) or not ticket:
                raise ScheduleFeishuSyncError("飞书未返回导出任务编号")
            task_url = f"{_EXPORT_TASK_URL}/{quote(ticket, safe='')}"

            while True:
                data = _export_response_data(
                    await client.get(task_url, params={"token": spreadsheet_token}),
                    "查询导出任务",
                )
                result = data.get("result")
                if not isinstance(result, dict):
                    raise ScheduleFeishuSyncError("飞书未返回导出任务状态")
                status = result.get("job_status")
                if status == 0:
                    break
                if status in (109, 110):
                    raise ScheduleFeishuSyncError("飞书应用没有工作簿导出权限")
                if status not in (1, 2):
                    details = f"（状态 {status}）" if type(status) is int else ""
                    raise ScheduleFeishuSyncError(f"飞书工作簿导出任务失败{details}")
                await asyncio.sleep(_EXPORT_POLL_SECONDS)

            file_token = result.get("file_token")
            if not isinstance(file_token, str) or not file_token:
                raise ScheduleFeishuSyncError("飞书未返回导出文件标识")
            size = result.get("file_size")
            if type(size) is int and size > _MAX_EXPORT_BYTES:
                raise ScheduleFeishuSyncError("飞书导出的工作簿超过 32 MB")
            file_url = f"{_EXPORT_TASK_URL}/file/{quote(file_token, safe='')}/download"
            content = bytearray()
            async with client.stream("GET", file_url) as response:
                if response.status_code != 200:
                    raise ScheduleFeishuSyncError(
                        f"飞书工作簿下载失败（HTTP {response.status_code}）"
                    )
                async for chunk in response.aiter_bytes(chunk_size=64 * 1024):
                    if len(content) + len(chunk) > _MAX_EXPORT_BYTES:
                        raise ScheduleFeishuSyncError("飞书导出的工作簿超过 32 MB")
                    content.extend(chunk)
    except (TimeoutError, httpx.TimeoutException):
        raise ScheduleFeishuSyncError("飞书工作簿导出超时") from None
    except httpx.HTTPError:
        raise ScheduleFeishuSyncError("无法连接飞书导出服务") from None

    try:
        with ZipFile(BytesIO(content)) as workbook:
            workbook.getinfo("xl/workbook.xml")
            workbook.getinfo("[Content_Types].xml")
    except (BadZipFile, KeyError):
        raise ScheduleFeishuSyncError("飞书未返回有效的 Excel 工作簿") from None
    return bytes(content)


def export_snapshot_xlsx(snapshot: dict[str, Any]) -> bytes:
    """将单张排产表的数据快照写成可下载的 Excel。"""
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


def _fingerprint(
    config: ProductionFeishuConfig, rows: list[list[Any]], merges: list[dict[str, Any]]
) -> str:
    """只比较选定工作表的原始内容。保留内部空行、位置和有效合并区域。"""
    normalized = []
    for row in rows:
        cells = ["" if cell is None else str(cell) for cell in row]
        while cells and not cells[-1].strip():
            cells.pop()
        normalized.append(cells)
    while normalized and not normalized[-1]:
        normalized.pop()
    if not normalized:
        raise ScheduleFeishuSyncError("排产工作表为空，已保留原存档")
    width = max(map(len, normalized))
    regions = sorted(
        (m["s"]["r"], m["s"]["c"], m["e"]["r"], m["e"]["c"])
        for m in merges
        if m["s"]["r"] < len(normalized) and m["s"]["c"] < width
    )
    payload = json.dumps(
        [config.bitable_app_token, config.table_id, normalized, regions],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode()).hexdigest()


async def _latest_feishu(
    session: AsyncSession, product_code: str
) -> ScheduleExcelArchive | None:
    """手动上传不改变飞书比对基准，即使上传的是同名导出文件。"""
    archive = ScheduleExcelArchive
    matches = await session.scalars(
        select(archive)
        .where(
            archive.product_code == product_code,
            archive.is_deleted.is_(False),
            archive.original_path.startswith("schedule_excel/feishu-", autoescape=True),
        )
        .options(
            load_only(
                archive.id,
                archive.file_name,
                archive.original_path,
                archive.sheet_name,
                archive.created_at,
                archive.feishu_fingerprint,
            )
        )
        .order_by(archive.created_at.desc())
        .limit(1)
    )
    return matches.first()


async def sync_schedule_excel(
    config: ProductionFeishuConfig, session: AsyncSession
) -> dict[str, Any]:
    """同步入口（sync_config_by_target 路由）：读飞书排产 → 快照 → 存档。

    延迟导入 schedule_excel_service 避免模块级互引；
    走 create_archive 同一管道，块识别/历史冻结逻辑与 Excel 上传一致。
    """
    from app.modules.production import (
        fermentation_board_service,
        schedule_excel_service,
    )

    product_code = PRODUCT_CODES.get(config.product_name)
    if product_code is None:
        raise ValueError("该产品不支持排产同步")

    app_secret = decrypt_secret(config.encrypted_app_secret)
    headers = await _tenant_headers_for(config.app_id, app_secret)
    snapshot = await _fetch_schedule_snapshot(
        config.bitable_app_token, config.table_id, headers
    )
    # 旧配置和后续被替换的工作表也要核对，避免发起无效导出、写入文件。
    fermentation_board_service.validate_schedule_product(snapshot["rows"], product_code)

    fingerprint = _fingerprint(config, snapshot["rows"], snapshot["merges"])
    previous = await _latest_feishu(session, product_code)
    if previous is not None and previous.feishu_fingerprint is None:
        # 仅在旧表内容可核对时补齐基准，不能将冻结后的不同内容当成原表。
        await session.refresh(previous, ["rows", "merges"])
        if (
            previous.sheet_name == snapshot["sheet_name"]
            and any(str(cell or "").strip() for row in previous.rows for cell in row)
            and _fingerprint(config, previous.rows, previous.merges) == fingerprint
        ):
            previous.feishu_fingerprint = fingerprint
            await session.flush()

    same = previous if previous and previous.feishu_fingerprint == fingerprint else None
    settings = get_settings()
    root = Path(settings.UPLOAD_DIR)
    if same:
        summary = {
            "archive_id": str(same.id),
            "file_name": same.file_name,
            "sheet": same.sheet_name,
            "row_count": snapshot["row_count"],
            "archive_status": "unchanged",
        }
        if (
            same.file_name.startswith("飞书排产导出_")
            and (root / same.original_path).is_file()
        ):
            return summary

    stamp = datetime.now(BEIJING_TZ).strftime("%Y%m%d")
    try:
        content = await _download_feishu_workbook(config.bitable_app_token, headers)
    except ScheduleFeishuSyncError as exc:
        if same:
            return {**summary, "archive_status": "pending_export"}
        logger.warning("[排产飞书同步] %s，保存排产快照", exc)
        prefix = "飞书排产快照"
        content = export_snapshot_xlsx(snapshot)
    else:
        prefix = "飞书排产导出"
        # 导出任务是异步的，若期间原表有修改，不能把新版工作簿挂到旧存档。
        verified = await _fetch_schedule_snapshot(
            config.bitable_app_token, config.table_id, headers
        )
        if _fingerprint(config, verified["rows"], verified["merges"]) != fingerprint:
            raise ScheduleFeishuSyncError("导出期间排产表已变更，请重新同步")

    archive_dir = root / _UPLOAD_SUB_DIR
    archive_dir.mkdir(parents=True, exist_ok=True)
    object_name = f"feishu-{uuid.uuid4().hex}.xlsx"
    (archive_dir / object_name).write_bytes(content)
    relative_path = f"{_UPLOAD_SUB_DIR}/{object_name}"

    try:
        if same:
            day = same.created_at.astimezone(BEIJING_TZ).strftime("%Y%m%d")
            same.file_name = f"飞书排产导出_{day}.xlsx"
            same.original_path = relative_path
            await session.flush()
            return {
                **summary,
                "archive_status": "recovered",
                "file_name": same.file_name,
            }
        archive, report = await schedule_excel_service.create_archive(
            session,
            product_code=product_code,
            file_name=f"{prefix}_{stamp}.xlsx",
            sheet_name=snapshot["sheet_name"],
            original_path=relative_path,
            feishu_fingerprint=fingerprint,
            rows=snapshot["rows"],
            merges=snapshot["merges"],
            col_widths=snapshot["col_widths"],
            row_count=snapshot["row_count"],
            col_count=snapshot["col_count"],
        )
    except ValueError:
        (archive_dir / object_name).unlink(missing_ok=True)
        raise
    logger.info(
        "[排产飞书同步] product=%s sheet=%s archive=%s",
        product_code,
        snapshot["sheet_name"],
        archive.id,
    )
    return {
        "archive_id": str(archive.id),
        "archive_status": (
            "snapshot"
            if prefix == "飞书排产快照"
            else "initial"
            if previous is None
            else "archived"
        ),
        "file_name": archive.file_name,
        "sheet": snapshot["sheet_name"],
        "row_count": snapshot["row_count"],
        "merge_report": report,
    }
