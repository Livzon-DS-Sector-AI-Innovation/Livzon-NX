"""103 workshop's fixed FA 450 workbook endpoints."""

from uuid import UUID

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.production.fa450_feishu import (
    Fa450BatchLink,
    Fa450Connection,
    Fa450ConnectionCheck,
    Fa450WorkbookSnapshot,
    fa450_layout,
    probe_connection,
    read_snapshot,
    save_batch_link,
    save_connection,
    set_workbook_schedule,
    sync_workbook,
)
from app.modules.production.workbook_runs import WorkbookSchedule
from app.shared.module_api import create_module_router
from app.shared.module_registry import MODULES_BY_CODE
from app.shared.schemas import ApiResponseEnvelope

router = create_module_router(MODULES_BY_CODE["production"])
_SOURCE = "/fa/450-fermentation/source"


@router.get(_SOURCE, summary="查看450发酵飞书快照")
async def get_source(
    version: UUID | None = None,
    db: AsyncSession = Depends(get_db),
) -> ApiResponseEnvelope[Fa450WorkbookSnapshot]:
    return ApiResponseEnvelope(data=await read_snapshot(db, version))


@router.put(_SOURCE, summary="配置450发酵飞书原表")
async def put_source(
    body: Fa450Connection | WorkbookSchedule,
    db: AsyncSession = Depends(get_db),
) -> ApiResponseEnvelope[Fa450WorkbookSnapshot]:
    if isinstance(body, WorkbookSchedule):
        return ApiResponseEnvelope(
            data=await set_workbook_schedule(db, fa450_layout(), body)
        )
    return ApiResponseEnvelope(data=await save_connection(db, body))


@router.post(f"{_SOURCE}/test", summary="只读检查450发酵飞书连接和模板")
async def test_source(
    body: Fa450Connection,
    db: AsyncSession = Depends(get_db),
) -> ApiResponseEnvelope[Fa450ConnectionCheck]:
    return ApiResponseEnvelope(data=await probe_connection(db, body))


@router.post(f"{_SOURCE}/sync", summary="读取450发酵飞书原表")
async def sync_source(
    body: Fa450Connection | None = None,
    db: AsyncSession = Depends(get_db),
) -> ApiResponseEnvelope[Fa450WorkbookSnapshot]:
    if body is not None:
        return ApiResponseEnvelope(data=await save_connection(db, body, sync=True))
    return ApiResponseEnvelope(data=await sync_workbook(db))


@router.put(f"{_SOURCE}/batch-link", summary="确认450发酵批号对照")
async def put_batch_link(
    body: Fa450BatchLink,
    db: AsyncSession = Depends(get_db),
) -> ApiResponseEnvelope[Fa450WorkbookSnapshot]:
    return ApiResponseEnvelope(data=await save_batch_link(db, body))
