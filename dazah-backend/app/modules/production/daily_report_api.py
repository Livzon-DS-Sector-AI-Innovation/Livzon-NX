"""生产日报查询、版本归档与导出。"""

from datetime import date
from typing import Any, Literal
from urllib.parse import quote

from fastapi import Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.response import success_response
from app.modules.production.daily_report_export import export_report
from app.modules.production.daily_report_service import (
    WORKSHOPS,
    DailyReport,
    archive_report,
    read_report,
)
from app.modules.production.schedule_anomaly_api import (
    _beijing_today,
    _can_read_batch_actuals,
    _require_visible_product,
)
from app.platform.identity.deps import CurrentUser
from app.shared.module_api import create_module_router
from app.shared.module_registry import MODULES_BY_CODE
from app.shared.schemas import ApiResponseEnvelope

router = create_module_router(MODULES_BY_CODE["production"])


class ArchiveDailyReport(BaseModel):
    day: date
    products: str = Field(min_length=1, max_length=64)
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    expected_version: int = Field(ge=0)
    reason: str = Field("", max_length=255)


async def _products(db: AsyncSession, user: CurrentUser, products: str) -> list[str]:
    selected = sorted(set(products.split(",")))
    for product in selected:
        if product not in WORKSHOPS:
            raise HTTPException(422, "请选择有效的日报产品")
        _require_visible_product(product)
        if not await _can_read_batch_actuals(db, user, product):
            raise HTTPException(403, "无权查看所选产品的发酵实绩")
    return selected


async def _report(
    day: date,
    products: str = Query(min_length=1, max_length=64),
    version: int | None = Query(None, ge=1),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = None,
) -> DailyReport:
    selected = await _products(db, current_user, products)
    return await read_report(db, day, selected, _beijing_today(), version)


@router.get(
    "/daily-reports",
    summary="查询生产日报及版本",
    response_model=ApiResponseEnvelope[DailyReport],
)
async def get_daily_report(report: DailyReport = Depends(_report)) -> Any:
    return success_response(data=report.model_dump())


@router.post(
    "/daily-reports/archive",
    summary="确认归档生产日报",
    response_model=ApiResponseEnvelope[DailyReport],
)
async def confirm_daily_report(
    body: ArchiveDailyReport,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = None,
) -> Any:
    if current_user is None:
        raise HTTPException(401, "请先登录")
    selected = await _products(db, current_user, body.products)
    report = await archive_report(
        db,
        body.day,
        selected,
        _beijing_today(),
        body.digest,
        body.expected_version,
        body.reason,
        current_user,
    )
    return success_response(data=report.model_dump())


@router.get("/daily-reports/export", summary="导出生产日报")
async def download_daily_report(
    format: Literal["xlsx", "pdf"], report: DailyReport = Depends(_report)
) -> Response:
    content = await export_report(report, format)
    label = f"V{report.version}" if report.version else "实时"
    name = f"生产日报_{report.content.day}_{label}.{format}"
    return Response(
        content,
        media_type="application/pdf"
        if format == "pdf"
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}",
            "Cache-Control": "private, no-store",
        },
    )
