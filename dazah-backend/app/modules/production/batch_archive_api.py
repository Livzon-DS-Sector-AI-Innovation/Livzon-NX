"""Production batch case file, version confirmation and PDF export."""

from datetime import datetime
from html import escape
from urllib.parse import quote

from fastapi import Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.response import success_response
from app.modules.production.batch_archive_service import (
    BatchArchive,
    BatchId,
    ConfirmArchive,
    confirm_archive,
    read_archive,
)
from app.modules.production.daily_report_export import render_pdf
from app.modules.production.public_api import (
    SHANGHAI,
    batch_product_name,
    visible_batch_products,
)
from app.platform.identity.deps import require_current_user
from app.platform.identity.models import User
from app.shared.module_api import create_module_router
from app.shared.module_registry import MODULES_BY_CODE
from app.shared.schemas import ApiResponseEnvelope

router = create_module_router(MODULES_BY_CODE["production"])


def _local_time(value: datetime) -> str:
    return value.astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M")


async def archive_for_request(
    product: str,
    batch_no: BatchId,
    version: int | None = Query(None, ge=1),
    db: AsyncSession = Depends(get_db),
    actor: User = Depends(require_current_user),
) -> BatchArchive:
    return await read_archive(db, actor, product, batch_no, version)


@router.get(
    "/batch-archives",
    response_model=ApiResponseEnvelope[BatchArchive],
    summary="查询生产批次电子档案",
)
async def get_archive(report: BatchArchive = Depends(archive_for_request)) -> object:
    return success_response(report.model_dump(mode="json"))


@router.post(
    "/batch-archives",
    response_model=ApiResponseEnvelope[BatchArchive],
    summary="确认批次档案归档及修订",
)
async def archive_batch(
    body: ConfirmArchive,
    db: AsyncSession = Depends(get_db),
    actor: User = Depends(require_current_user),
) -> object:
    result = await confirm_archive(db, actor, body)
    return success_response(result.model_dump(mode="json"))


@router.get("/batch-archives/export", summary="导出批次电子档案 PDF")
async def export_archive(
    report: BatchArchive = Depends(archive_for_request),
    db: AsyncSession = Depends(get_db),
    actor: User = Depends(require_current_user),
) -> Response:
    content = report.content
    if content.product not in await visible_batch_products(db, actor, export=True):
        raise HTTPException(403, "无权导出该产品的批次档案")
    batch = content.batch
    label = f"V{report.version}" if report.version else "实时"
    name = f"批次档案_{batch.batch_no}_{label}"
    version = next(
        (item for item in report.versions if item.version == report.version), None
    )
    rows = [
        ("产品", batch_product_name(content.product)),
        ("批号", batch.batch_no),
        ("实际使用设备", "、".join(batch.actual_tanks or [])),
        ("进罐", batch.inoculated_at),
        ("放罐", batch.dumped_at),
        ("放罐产量（kg）", batch.yield_kg),
        ("产量来源", batch.yield_source),
        ("待核对", "、".join(report.missing)),
    ]
    if version:
        rows.extend(
            [
                ("归档人", version.author),
                ("归档时间", _local_time(version.created_at)),
                ("归档原因", version.reason),
                ("缺项说明", version.missing_reason),
            ]
        )
    rows.extend(
        (
            step.stage_label,
            f"{step.batch_no} {step.date} "
            f"{step.planned_time or ''} {step.tank_no or ''}",
        )
        for step in batch.events
    )
    for change in batch.changes:
        if change.restored:
            state = "已恢复"
        elif change.dismissed:
            state = "不用处理"
        elif change.explained:
            state = "已说明"
        else:
            state = "未补录原因"
        rows.append(
            (
                "排产变动",
                f"{change.batch_no} {change.stage_label} {change.change_label} "
                f"{change.old_at or '—'} {change.tank_no or ''} → "
                f"{change.new_at or '—'} {change.new_tank_no or ''} · {state}",
            )
        )
    rows.extend(
        ("异常登记", f"{anomaly.anomaly_type_label} {anomaly.reason or ''}")
        for anomaly in batch.anomalies
    )
    outcomes = {
        "delayed": "延期",
        "moved": "换罐",
        "reduced": "减批",
        "cancelled": "取消",
        "none": "无影响",
    }
    for event in content.downtime:
        recovery = _local_time(event.ended_at) if event.ended_at else "停机中"
        rows.append(
            (
                "设备停机",
                f"{event.equipment_name} {_local_time(event.started_at)}"
                f" 至 {recovery} · {event.reason}",
            )
        )
        for impact in event.impacts:
            loss = (
                "损失待核对" if impact.loss_kg is None else f"损失 {impact.loss_kg} kg"
            )
            rows.append(
                (
                    "本批影响",
                    f"{outcomes[impact.outcome]} · {loss}"
                    f" · {impact.note} · {impact.confirmed_by}",
                )
            )
    rows.extend(
        (
            "质控附件",
            f"第 {photo.sheet_number} 页 V{photo.version} {photo.original_filename}",
        )
        for photo in content.photos
    )
    html = (
        '<!doctype html><meta charset="utf-8"><style>body{font:14px sans-serif}'
        "table{width:100%;border-collapse:collapse}tr{break-inside:avoid}"
        "td,th{border:1px solid #91a1b1;padding:7px;text-align:left}</style>"
        f"<h1>{escape(name)}</h1><table>"
        + "".join(
            f"<tr><th>{escape(k)}</th>"
            f"<td>{escape(str(v)) if v is not None else '—'}</td></tr>"
            for k, v in rows
        )
        + "</table>"
    )
    filename = quote(name + ".pdf", safe="")
    return Response(
        await render_pdf(html),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
            "Cache-Control": "private, no-store",
        },
    )
