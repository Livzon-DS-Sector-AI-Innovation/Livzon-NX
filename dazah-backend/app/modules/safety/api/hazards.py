"""Safety API — hazards endpoints."""

import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db
from app.core.deps import CurrentUser, get_current_user
from app.core.response import ApiResponse
from app.core.upload_security import read_upload_secure
from app.modules.safety.page_scope import (
    ledger_department_scope,
    reject_direct_workflow_edit,
    require_ledger_department,
)
from app.modules.safety.reporting.api import router as reporting_router
from app.modules.safety.schemas import (
    DepartmentLeaderResponse,
    HazardReportCreate,
    HazardReportResponse,
    HazardReportRunAIRequest,
    HazardReportUpdate,
    HazardStatsResponse,
    RectificationReplyRequest,
    VerifyLevelRequest,
)
from app.modules.safety.service import (
    SafetyService,
)

hazards_router = APIRouter()
hazards_router.include_router(reporting_router)

_HAZARD_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


@hazards_router.get("/hazards", response_model=ApiResponse, summary="获取隐患列表")
async def get_hazards(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    status: str | None = None,
    rectification_status: str | None = None,
    hazard_type: str | None = None,
    hazard_level: str | None = None,
    hazard_category: str | None = None,
    inspection_category: str | None = None,
    department: str | None = None,
    keyword: str | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> Any:
    """获取隐患列表"""
    service = SafetyService(db)
    skip = (page - 1) * page_size
    items, total = await service.get_hazards(
        skip,
        page_size,
        status,
        rectification_status,
        hazard_type,
        hazard_level,
        hazard_category,
        inspection_category,
        department,
        keyword,
    )
    return ApiResponse(
        data=[HazardReportResponse.model_validate(h) for h in items],
        meta={"page": page, "page_size": page_size, "total": total},
    )


@hazards_router.get(
    "/hazards/stats", response_model=ApiResponse, summary="获取隐患统计数据"
)
async def get_hazard_stats(
    db: AsyncSession = Depends(get_db),
) -> Any:
    """获取授权部门范围内的隐患统计，不受分页和列表筛选影响。"""
    service = SafetyService(db)
    stats = await service.get_hazard_stats()
    return ApiResponse(data=HazardStatsResponse(**stats))


@hazards_router.get(
    "/hazards/department-leader", response_model=ApiResponse, summary="查询部门负责人"
)
async def get_department_leader(
    department_name: str = Query(..., min_length=1, description="部门名称"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """根据部门名称查询部门负责人姓名。

    优先精确匹配，找不到时自动模糊匹配。
    数据来源：identity.departments 和 identity.users（每日同步自飞书）。
    """
    from app.modules.safety.feishu import IdentityResolver

    scope = await ledger_department_scope(db)
    require_ledger_department(scope, department_name)
    resolver = IdentityResolver(db)
    person = await resolver.resolve_department_leader(department_name)
    if person is None:
        return ApiResponse(
            code=404, message=f"未找到部门 '{department_name}' 或其负责人"
        )
    require_ledger_department(scope, person.department)
    return ApiResponse(
        data=DepartmentLeaderResponse(
            department=person.department or department_name,
            leader_name=person.name,
            leader_id=person.id or None,
        )
    )


@hazards_router.get(
    "/hazards/{hazard_id}", response_model=ApiResponse, summary="获取隐患详情"
)
async def get_hazard(
    hazard_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> Any:
    """获取隐患详情"""
    service = SafetyService(db)
    item = await service.get_hazard(hazard_id)
    if not item:
        return ApiResponse(code=404, message="隐患不存在")
    return ApiResponse(data=HazardReportResponse.model_validate(item))


@hazards_router.post("/hazards", response_model=ApiResponse, summary="创建隐患")
async def create_hazard(
    data: HazardReportCreate,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> Any:
    """创建隐患"""
    service = SafetyService(db)
    item = await service.create_hazard(data)
    await db.commit()
    return ApiResponse(data=HazardReportResponse.model_validate(item))


@hazards_router.put(
    "/hazards/{hazard_id}", response_model=ApiResponse, summary="更新隐患"
)
async def update_hazard(
    hazard_id: uuid.UUID,
    data: HazardReportUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> Any:
    """更新隐患"""
    reject_direct_workflow_edit(
        data, "status", "rectification_status",
        "script1_review_status", "script2_review_status",
    )
    service = SafetyService(db)
    item = await service.update_hazard(hazard_id, data)
    if not item:
        return ApiResponse(code=404, message="隐患不存在")
    await db.commit()
    return ApiResponse(data=HazardReportResponse.model_validate(item))


@hazards_router.post(
    "/hazards/{hazard_id}/upload-photo",
    response_model=ApiResponse,
    summary="上传隐患图片",
)
async def upload_hazard_photo(
    hazard_id: uuid.UUID,
    file: UploadFile,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> Any:
    """上传隐患缺陷图片，追加到 defect_photos JSON 数组"""

    filename, content = await read_upload_secure(
        file,
        max_bytes=get_settings().MAX_UPLOAD_SIZE_MB * 1024 * 1024,
        allowed_extensions=_HAZARD_IMAGE_EXTENSIONS,
        what="图片",
    )
    service = SafetyService(db)
    if await service.get_hazard(hazard_id) is None:
        return ApiResponse(code=404, message="隐患不存在")

    upload_dir = Path("uploads") / "safety" / "hazard"
    upload_dir.mkdir(parents=True, exist_ok=True)
    safe_name = (
        f"hazard_{hazard_id}_{int(datetime.now().timestamp())}_"
        f"{uuid.uuid4().hex}{Path(filename).suffix.lower()}"
    )
    file_path = upload_dir / safe_name
    file_path.write_bytes(content)

    item = await service.upload_hazard_photo(
        hazard_id, filename, str(file_path)
    )
    if not item:
        file_path.unlink(missing_ok=True)
        return ApiResponse(code=404, message="隐患不存在")
    await db.commit()
    return ApiResponse(data=HazardReportResponse.model_validate(item))


@hazards_router.post(
    "/hazards/{hazard_id}/upload-rectification-photo",
    response_model=ApiResponse,
    summary="上传整改图片",
)
async def upload_rectification_photo(
    hazard_id: uuid.UUID,
    file: UploadFile,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> Any:
    """上传整改后图片，追加到 rectification_photos JSON 数组"""

    _filename, content = await read_upload_secure(
        file,
        max_bytes=get_settings().MAX_UPLOAD_SIZE_MB * 1024 * 1024,
        allowed_extensions=_HAZARD_IMAGE_EXTENSIONS,
        what="图片",
    )
    service = SafetyService(db)
    if await service.get_hazard(hazard_id) is None:
        return ApiResponse(code=404, message="隐患不存在")

    upload_dir = Path("uploads") / "safety" / "hazard"
    upload_dir.mkdir(parents=True, exist_ok=True)
    safe_name = (
        f"rectification_{hazard_id}_{int(datetime.now().timestamp())}_"
        f"{uuid.uuid4().hex}{Path(_filename).suffix.lower()}"
    )
    file_path = upload_dir / safe_name
    file_path.write_bytes(content)

    item = await service.upload_rectification_photo(hazard_id, str(file_path))
    if not item:
        file_path.unlink(missing_ok=True)
        return ApiResponse(code=404, message="隐患不存在")
    await db.commit()
    return ApiResponse(data=HazardReportResponse.model_validate(item))


@hazards_router.post(
    "/hazards/{hazard_id}/rectification/start",
    response_model=ApiResponse,
    summary="开始整改",
)
async def start_rectification(
    hazard_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> Any:
    """开始整改"""
    service = SafetyService(db)
    item = await service.start_rectification(hazard_id)
    if not item:
        return ApiResponse(code=400, message="无法开始整改，当前状态不允许")
    await db.commit()
    return ApiResponse(data=HazardReportResponse.model_validate(item))


@hazards_router.post(
    "/hazards/{hazard_id}/rectification/reply",
    response_model=ApiResponse,
    summary="整改回复",
)
async def reply_rectification(
    hazard_id: uuid.UUID,
    data: RectificationReplyRequest,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> Any:
    """责任人提交整改回复（含纠正预防措施），
    rectification_status: in_progress → replied
    """
    service = SafetyService(db)
    item = await service.reply_rectification(
        hazard_id,
        reply_content=data.reply_content,
        rectification_photos=data.rectification_photos,
        corrective_preventive_measures=data.corrective_preventive_measures,
        rectification_reply=data.rectification_reply,
        actual_completion_date=data.actual_completion_date,
    )
    if not item:
        return ApiResponse(code=400, message="无法回复，当前状态不允许")
    await db.commit()
    return ApiResponse(data=HazardReportResponse.model_validate(item))


@hazards_router.post(
    "/hazards/{hazard_id}/rectification/verify-level",
    response_model=ApiResponse,
    summary="三级复核",
)
async def verify_level(
    hazard_id: uuid.UUID,
    data: VerifyLevelRequest,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> Any:
    """三级复核确认：1=一级(部门负责人), 2=二级(分管领导), 3=三级(隐患发现人)"""
    if current_user is None:
        return ApiResponse(code=401, message="请先登录")
    service = SafetyService(db)
    item = await service.verify_level(
        hazard_id,
        level=data.level,
        action=data.action,
        opinion=data.opinion,
        user_id=current_user.id,
        user_name=current_user.name,
    )
    if not item:
        return ApiResponse(code=400, message="无法复核，当前状态不允许")
    await db.commit()
    return ApiResponse(data=HazardReportResponse.model_validate(item))


@hazards_router.post(
    "/hazards/{hazard_id}/rectification/rework",
    response_model=ApiResponse,
    summary="重新整改",
)
async def rework_rectification(
    hazard_id: uuid.UUID,
    data: RectificationReplyRequest,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> Any:
    """复核驳回后重新整改，rejected → replied，重置所有复核级别"""
    if current_user is None:
        return ApiResponse(code=401, message="请先登录")
    service = SafetyService(db)
    item = await service.rework_rectification(
        hazard_id,
        reply_content=data.reply_content,
        rectification_photos=data.rectification_photos,
        user_id=current_user.id,
        user_name=current_user.name,
    )
    if not item:
        return ApiResponse(code=400, message="无法重新整改，当前状态不允许")
    await db.commit()
    return ApiResponse(data=HazardReportResponse.model_validate(item))


@hazards_router.delete(
    "/hazards/{hazard_id}", response_model=ApiResponse, summary="删除隐患"
)
async def delete_hazard(
    hazard_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> Any:
    """删除隐患"""
    service = SafetyService(db)
    result = await service.delete_hazard(hazard_id)
    if not result:
        return ApiResponse(code=404, message="隐患不存在")
    await db.commit()
    return ApiResponse(message="删除成功")


@hazards_router.post(
    "/hazards/{hazard_id}/ai/run/{script_number}",
    response_model=ApiResponse,
    summary="执行隐患AI工作流",
)
async def run_hazard_ai(
    hazard_id: uuid.UUID,
    script_number: int,
    data: HazardReportRunAIRequest | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> Any:
    """执行隐患AI工作流脚本。AI从已有数据库数据读取上下文，无需额外传入参数。"""
    service = SafetyService(db)
    item = await service.run_hazard_ai_script(hazard_id, script_number)
    if item is None:
        return ApiResponse(
            code=400, message="无法执行AI工作流，当前状态不允许或前置步骤未完成"
        )
    await db.commit()
    return ApiResponse(data=HazardReportResponse.model_validate(item))
