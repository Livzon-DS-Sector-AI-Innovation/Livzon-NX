"""Read-only Feishu source endpoints for CAPA plan tracking."""

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser
from app.core.exceptions import AppException
from app.core.response import paginated_response, success_response
from app.modules.quality.api.deps import require_user as _require_user
from app.modules.quality.service.feishu_capa import (
    get_capa_plan_track_record,
    list_capa_plan_tracks,
)
from app.shared.schemas import ApiResponseEnvelope

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/feishu")


# ══════════════════════════════════════════════
#  CAPA 计划跟踪
# ══════════════════════════════════════════════


@router.get(
    "/capa-plan-tracks",
    summary="获取飞书CAPA计划跟踪列表",
    response_model=ApiResponseEnvelope[list[dict[str, Any]]],
)
async def api_list_capa_plan_tracks(
    keyword: str | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    current_user: CurrentUser = None,
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    """获取飞书CAPA计划跟踪列表，支持关键词检索与分页。"""
    _require_user(current_user)
    try:
        result = await list_capa_plan_tracks(
            db, keyword=keyword, page=page, page_size=page_size
        )
        return paginated_response(
            data=result["items"],
            page=result["page"],
            page_size=result["page_size"],
            total=result["total"],
        )
    except (AppException, HTTPException):
        raise
    except Exception as error:
        logger.warning("Feishu CAPA plan list failed: %s", type(error).__name__)
        raise AppException(
            status_code=500, message="服务暂时不可用，请稍后重试"
        ) from None


@router.get(
    "/capa-plan-tracks/{record_id}",
    summary="获取飞书CAPA计划跟踪详情",
    response_model=ApiResponseEnvelope[dict[str, Any]],
)
async def api_get_capa_plan_track_record(
    record_id: str,
    current_user: CurrentUser = None,
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    """根据记录 ID 获取单条飞书CAPA计划跟踪详情。"""
    _require_user(current_user)
    try:
        result = await get_capa_plan_track_record(db, record_id)
        return success_response(data=result)
    except (AppException, HTTPException):
        raise
    except Exception as error:
        logger.warning("Feishu CAPA plan detail failed: %s", type(error).__name__)
        raise AppException(
            status_code=500, message="服务暂时不可用，请稍后重试"
        ) from None
