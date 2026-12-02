import uuid
from datetime import date, datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any
from uuid import UUID

from fastapi import Depends, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db
from app.core.response import paginated_response, success_response
from app.core.upload_security import stream_upload_to_path, validate_upload_metadata
from app.modules.production.label_verification_schemas import (
    LabelVerificationCreate,
    LabelVerificationUpdate,
)
from app.modules.production.label_verification_service import LabelVerificationService
from app.modules.production.label_verification_video_service import (
    LabelVerificationVideoService,
)
from app.shared.module_api import create_module_router
from app.shared.module_registry import MODULES_BY_CODE
from app.shared.schemas import PageParams

LABEL_VIDEO_DIRECTORY = "label-verification"
LABEL_VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv", ".webm"}


# 标签复核由生产管理页面承载，必须和页面权限目录使用同一业务模块。
router = create_module_router(MODULES_BY_CODE["production"])


def get_label_verification_service(
    session: AsyncSession = Depends(get_db),
) -> LabelVerificationService:
    return LabelVerificationService(session)


# ─── LabelVerification Routes ───


@router.get("/label-verifications", summary="标签复核记录列表")
async def list_label_verifications(
    batch_number: str | None = Query(None, description="批号搜索"),
    product_name: str | None = Query(None, description="产品名称搜索"),
    result_status: str | None = Query(None, description="结论状态筛选"),
    start_date: date | None = Query(None, description="复核日期起始"),
    end_date: date | None = Query(None, description="复核日期截止"),
    page_params: PageParams = Depends(),
    service: LabelVerificationService = Depends(get_label_verification_service),
) -> Any:
    verifications, total = await service.list_verifications(
        batch_number=batch_number,
        product_name=product_name,
        result_status=result_status,
        start_date=start_date,
        end_date=end_date,
        page=page_params.page,
        page_size=page_params.page_size,
    )
    data = [v.model_dump(mode="json") for v in verifications]
    return paginated_response(
        data=data,
        page=page_params.page,
        page_size=page_params.page_size,
        total=total,
    )


@router.post("/label-verifications", summary="创建标签复核记录")
async def create_label_verification(
    payload: LabelVerificationCreate,
    service: LabelVerificationService = Depends(get_label_verification_service),
) -> Any:
    verification = await service.create_verification(payload)
    return success_response(
        data=verification.model_dump(mode="json"),
        message="标签复核记录创建成功",
        status_code=201,
    )


@router.get("/label-verifications/statistics", summary="标签复核统计")
async def get_label_verification_statistics(
    service: LabelVerificationService = Depends(get_label_verification_service),
) -> Any:
    stats = await service.get_statistics()
    return success_response(data=stats.model_dump(mode="json"))


@router.get(
    "/label-verifications/batch/{batch_number}",
    summary="按批号查询历史记录",
)
async def get_verifications_by_batch(
    batch_number: str,
    service: LabelVerificationService = Depends(get_label_verification_service),
) -> Any:
    verifications = await service.get_by_batch_number(batch_number)
    data = [v.model_dump(mode="json") for v in verifications]
    return success_response(data=data)


@router.get(
    "/label-verifications/{verification_id}",
    summary="标签复核记录详情",
)
async def get_label_verification(
    verification_id: UUID,
    service: LabelVerificationService = Depends(get_label_verification_service),
) -> Any:
    verification = await service.get_verification(verification_id)
    return success_response(
        data=verification.model_dump(mode="json"),
    )


@router.put(
    "/label-verifications/{verification_id}",
    summary="更新标签复核记录",
)
async def update_label_verification(
    verification_id: UUID,
    payload: LabelVerificationUpdate,
    service: LabelVerificationService = Depends(get_label_verification_service),
) -> Any:
    verification = await service.update_verification(verification_id, payload)
    return success_response(
        data=verification.model_dump(mode="json"),
        message="标签复核记录更新成功",
    )


@router.delete(
    "/label-verifications/{verification_id}",
    summary="删除标签复核记录",
)
async def delete_label_verification(
    verification_id: UUID,
    service: LabelVerificationService = Depends(get_label_verification_service),
) -> Any:
    await service.delete_verification(verification_id)
    return success_response(message="标签复核记录删除成功")


def resolve_upload_path(upload_dir: str, file_key: str) -> Path:
    """Resolve a label video key returned by upload or its legacy basename."""
    key = PurePosixPath(file_key.replace("\\", "/"))
    if (
        PureWindowsPath(file_key).anchor
        or key.parts not in ((key.name,), (LABEL_VIDEO_DIRECTORY, key.name))
        or ":" in key.name
        or key.suffix.lower() not in LABEL_VIDEO_EXTENSIONS
    ):
        raise HTTPException(status_code=400, detail="文件路径非法")
    root = Path(upload_dir).resolve()
    directory = root / LABEL_VIDEO_DIRECTORY
    try:
        candidate = (directory / key.name).resolve()
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="文件路径非法") from exc
    if candidate != directory / key.name:
        raise HTTPException(status_code=400, detail="文件路径非法")
    if not candidate.is_file():
        raise HTTPException(status_code=404, detail="视频文件不存在")
    return candidate


@router.post(
    "/label-verifications/upload-video",
    summary="上传标签复核视频",
)
async def upload_label_verification_video(
    file: UploadFile,
    service: LabelVerificationService = Depends(get_label_verification_service),
) -> Any:
    """上传视频文件，返回文件 key 和文件名"""
    settings = get_settings()
    filename = validate_upload_metadata(file, allowed_extensions=LABEL_VIDEO_EXTENSIONS)
    suffix = Path(filename).suffix.lower()
    stored_name = f"video_{int(datetime.now().timestamp())}_{uuid.uuid4().hex}{suffix}"
    destination = Path(settings.UPLOAD_DIR) / LABEL_VIDEO_DIRECTORY / stored_name
    _, file_size = await stream_upload_to_path(
        file,
        destination,
        max_bytes=settings.VIDEO_UPLOAD_MAX_MB * 1024 * 1024,
        allowed_extensions=LABEL_VIDEO_EXTENSIONS,
        what="视频文件",
    )

    file_key = f"{LABEL_VIDEO_DIRECTORY}/{stored_name}"
    return success_response(
        data={
            "file_key": file_key,
            "file_name": filename,
            "file_size": file_size,
        },
        message="视频上传成功",
    )


@router.post(
    "/label-verifications/analyze-video",
    summary="分析标签复核视频",
)
async def analyze_label_verification_video(
    file_key: str = Query(..., description="上传接口返回的文件 key"),
    fps: float = Query(1.0, gt=0, le=10, description="抽帧频率"),
    service: LabelVerificationService = Depends(get_label_verification_service),
) -> Any:
    """分析视频中的标签信息，返回 AI 识别结果"""
    video_path = resolve_upload_path(get_settings().UPLOAD_DIR, file_key)
    result = await LabelVerificationVideoService().analyze_video(str(video_path), fps)
    return success_response(data=result, message="视频分析完成")


# ─── 自动对比接口 ───


class AutoCompareRequest(BaseModel):
    """自动对比请求体"""

    video_file_key: str = Field(..., description="视频文件 key")
    batch_number: str = Field(..., description="批号")
    product_name: str = Field("", description="产品名称")
    production_date: str = Field("", description="生产日期")
    expiry_date: str = Field("", description="有效期至")
    total_barrels: int | None = Field(None, description="总桶数")
    standard_barrels: int | None = Field(None, description="整桶数")
    remainder_barrel: int | None = Field(None, description="零头桶数")
    standard_weight: float | None = Field(None, description="整桶重量")
    remainder_weight: float | None = Field(None, description="零头重量")
    total_weight: float | None = Field(None, description="总重量")


@router.post(
    "/label-verifications/auto-compare",
    summary="自动对比视频与表单数据",
)
async def auto_compare_video(
    payload: AutoCompareRequest,
    service: LabelVerificationService = Depends(get_label_verification_service),
) -> Any:
    """
    自动分析视频中的标签信息，与表单数据逐项对比，返回 8 项核对结论。
    如果识别不全，会自动降低帧率重新分析。
    """
    video_path = resolve_upload_path(get_settings().UPLOAD_DIR, payload.video_file_key)
    result = await LabelVerificationVideoService().analyze_and_compare(
        str(video_path), payload.model_dump(exclude={"video_file_key"})
    )
    return success_response(data=result, message="自动对比完成")
