"""Safety API — 安全承诺车间分填报：配置管理与当日填报状态。"""

from __future__ import annotations

import re
from datetime import date as date_type
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, get_current_user
from app.modules.safety.service.commitment_workshops import (
    fills_progress,
    list_configs,
    save_configs,
    search_person_options,
)
from app.modules.safety.service.safety_commitment import shanghai_today
from app.shared.schemas import ApiResponseEnvelope

commitment_workshops_router = APIRouter()


@commitment_workshops_router.get(
    "/safety-commitment-workshops",
    response_model=ApiResponseEnvelope[list[dict[str, Any]]],
    summary="车间填报配置列表（按名称幂等补齐种子车间）",
)
async def list_workshop_configs(
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> ApiResponseEnvelope[list[dict[str, Any]]]:
    configs = await list_configs(db, ensure=True)
    payload = [
        {
            "id": str(cfg.id),
            "workshop_name": cfg.workshop_name,
            "reporter_open_id": cfg.reporter_open_id or "",
            "reporter_name": cfg.reporter_name or "",
            "sort_order": cfg.sort_order,
            "is_enabled": cfg.is_enabled,
        }
        for cfg in configs
    ]
    return ApiResponseEnvelope[list[dict[str, Any]]](data=payload)


@commitment_workshops_router.put(
    "/safety-commitment-workshops",
    response_model=ApiResponseEnvelope[list[dict[str, Any]]],
    summary="批量保存车间填报配置（名称/负责人/排序/启停，可增删）",
)
async def save_workshop_configs(
    payload: dict[str, Any],
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> ApiResponseEnvelope[list[dict[str, Any]]]:
    items = payload.get("items") or []
    configs = await save_configs(db, items)
    result = [
        {
            "id": str(cfg.id),
            "workshop_name": cfg.workshop_name,
            "reporter_open_id": cfg.reporter_open_id or "",
            "reporter_name": cfg.reporter_name or "",
            "sort_order": cfg.sort_order,
            "is_enabled": cfg.is_enabled,
        }
        for cfg in configs
    ]
    return ApiResponseEnvelope[list[dict[str, Any]]](data=result)


@commitment_workshops_router.get(
    "/safety-commitment-workshops/fills",
    response_model=ApiResponseEnvelope[dict[str, Any]],
    summary="当日各车间填报状态与明细（汇总进度）",
)
async def get_workshop_fills(
    date: date_type | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> ApiResponseEnvelope[dict[str, Any]]:

    progress = await fills_progress(db, date or shanghai_today())
    return ApiResponseEnvelope[dict[str, Any]](data=progress)


@commitment_workshops_router.get(
    "/safety-commitment-workshops/person-options",
    response_model=ApiResponseEnvelope[list[dict[str, Any]]],
    summary="全厂已绑定飞书的人员候选（填报人/安全部/签署人选人）",
)
async def search_workshop_person_options(
    keyword: str = Query(default=""),
    limit: int = Query(default=50, ge=1, le=200),
    open_ids: str = Query(default="", max_length=6000),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> ApiResponseEnvelope[list[dict[str, Any]]]:
    """open_ids 传逗号分隔 id 时按 id 精确回查姓名（设置页回显存量推送对象）。"""
    raw_ids = open_ids if isinstance(open_ids, str) else ""
    ids = [part for part in re.split(r"[,，\s]+", raw_ids) if part][:100]
    data = await search_person_options(
        db, keyword=keyword, limit=limit, open_ids=ids or None
    )
    return ApiResponseEnvelope[list[dict[str, Any]]](data=data)
