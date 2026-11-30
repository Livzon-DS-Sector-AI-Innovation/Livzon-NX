"""菌种排产任务 API routes."""

from typing import Any
from uuid import UUID

from fastapi import Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.response import success_response
from app.modules.production.seed_culture_schedule_models import SeedCultureScheduleTask
from app.modules.production.seed_culture_schedule_service import (
    SeedCultureScheduleService,
)
from app.shared.module_api import create_module_router
from app.shared.module_registry import MODULES_BY_CODE

router = create_module_router(MODULES_BY_CODE["production"])


def get_schedule_service(
    session: AsyncSession = Depends(get_db),
) -> SeedCultureScheduleService:
    return SeedCultureScheduleService(session)


def _task_out(task: SeedCultureScheduleTask) -> dict[str, Any]:
    return {
        "id": str(task.id),
        "product_name": task.product_name,
        "task_date": task.task_date.isoformat(),
        "task_type": task.task_type,
        "label": task.label,
        "batch_no": task.batch_no,
        "done": task.done,
    }


class GenerateRequest(BaseModel):
    product_name: str


class TaskPatchRequest(BaseModel):
    done: bool | None = None


@router.post(
    "/seed-culture-schedule/generate",
    summary="从最新排产归档生成菌种任务清单",
)
async def generate_seed_schedule(
    payload: GenerateRequest,
    svc: SeedCultureScheduleService = Depends(get_schedule_service),
) -> Any:
    try:
        result = await svc.generate_from_archive(payload.product_name)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return success_response(result)


@router.get("/seed-culture-schedule", summary="菌种任务清单（按日期升序）")
async def list_seed_schedule(
    product_name: str = Query(..., description="产品名称"),
    svc: SeedCultureScheduleService = Depends(get_schedule_service),
) -> Any:
    tasks = await svc.list_tasks(product_name)
    return success_response([_task_out(t) for t in tasks])


@router.patch("/seed-culture-schedule/{task_id}", summary="勾选/取消完成")
async def patch_seed_schedule_task(
    task_id: UUID,
    payload: TaskPatchRequest,
    svc: SeedCultureScheduleService = Depends(get_schedule_service),
) -> Any:
    if payload.done is None:
        raise HTTPException(status_code=422, detail="done 不能为空")
    try:
        task = await svc.set_done(task_id, payload.done)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return success_response(_task_out(task))
