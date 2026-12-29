from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import RequiredUser
from app.platform.identity.deps import SystemAdminUser, require_system_admin
from app.platform.identity.public_api import has_current_page_permission
from app.shared.schemas import ApiResponseEnvelope

from .schemas import (
    HazardDesigner,
    HazardDetail,
    HazardDirectory,
    HazardDirectoryImport,
    HazardFlowConfig,
    HazardFlowUpdate,
    HazardPage,
    Sheet,
)
from .service import ReportingService

router = APIRouter(prefix="/hazard-reporting", tags=["隐患台账上报"])
Db = Annotated[AsyncSession, Depends(get_db)]


@router.get("", summary="按发生车间查询隐患上报")
async def reports(
    db: Db,
    user: RequiredUser,
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    keyword: str = Query("", max_length=120),
    phase: str = Query("", max_length=16),
    mode: str = Query("", max_length=8),
    sheet: Sheet = "reports",
) -> ApiResponseEnvelope[HazardPage]:
    manager = await has_current_page_permission(
        db, user, "safety", sensitive_action="sync_config"
    )
    return ApiResponseEnvelope(
        data=await ReportingService(db).page(
            keyword, phase, mode, page, size, manager, sheet
        )
    )


@router.get("/config", summary="读取流程和可分配员工")
async def get_reporting_config(
    db: Db, user: RequiredUser
) -> ApiResponseEnvelope[HazardDesigner]:
    return ApiResponseEnvelope(data=await ReportingService(db).designer())


@router.get("/directory", summary="核对隐患专属应用可选人员")
async def reporting_directory(
    db: Db, user: RequiredUser
) -> ApiResponseEnvelope[HazardDirectory]:
    can_import = False
    if user.role == "admin":
        try:
            await require_system_admin(user, db)
            can_import = True
        except HTTPException as exc:
            if exc.status_code != 403:
                raise
    return ApiResponseEnvelope(
        data=await ReportingService(db).directory(can_import=can_import)
    )


@router.post("/directory/sync", summary="补齐隐患专属应用授权范围内缺少的员工身份")
async def sync_reporting_directory(
    data: HazardDirectoryImport, db: Db, user: SystemAdminUser
) -> ApiResponseEnvelope[HazardDirectory]:
    return ApiResponseEnvelope(
        data=await ReportingService(db).directory(
            can_import=True, revision=data.revision, actor=user.id
        )
    )


@router.put("/config", summary="保存隐患上报流程版本")
async def update_reporting_config(
    data: HazardFlowUpdate, db: Db, user: RequiredUser
) -> ApiResponseEnvelope[HazardFlowConfig]:
    return ApiResponseEnvelope(data=await ReportingService(db).publish(data, user.id))


@router.get("/records/{record_id}", summary="查询上报详情和历次处理记录")
async def reporting_detail(
    record_id: UUID, db: Db, user: RequiredUser
) -> ApiResponseEnvelope[HazardDetail]:
    return ApiResponseEnvelope(data=await ReportingService(db).detail(record_id))


@router.get(
    "/records/{record_id}/photos/{photo_id}",
    response_class=Response,
    responses={200: {"content": {"image/jpeg": {}}}},
    summary="查看已采纳的现场照片",
)
async def reporting_photo(
    record_id: UUID, photo_id: UUID, db: Db, user: RequiredUser
) -> Response:
    return Response(
        content=await ReportingService(db).photo(record_id, photo_id),
        media_type="image/jpeg",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/records/{record_id}/retry", summary="恢复分配或重试失败通知")
async def retry_reporting(
    record_id: UUID, db: Db, user: RequiredUser
) -> ApiResponseEnvelope[HazardDetail]:
    return ApiResponseEnvelope(
        data=await ReportingService(db).retry(record_id, user.id)
    )
