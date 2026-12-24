from datetime import date

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.response import success_response
from app.modules.environment.inspection_investigation import list_notifications
from app.modules.environment.inspection_ledger import (
    list_analysis,
    list_records,
    list_series,
    list_tabs,
    read_config,
    resolve_ledger_url,
    save_config,
    sync_ledger,
    test_config,
)

router = APIRouter()


class InspectionTabIn(BaseModel):
    table_id: str
    tab_name: str


class InspectionRecipientIn(BaseModel):
    table_id: str
    feishu_open_id: str
    display_name: str


class InspectionConfigIn(BaseModel):
    app_token: str = ""
    tables: list[InspectionTabIn] = Field(default_factory=list)
    recipients: list[InspectionRecipientIn] | None = None
    notify_time: str | None = None


class InspectionResolveIn(BaseModel):
    url: str


@router.get("/inspections/config", summary="读取设施巡查台账绑定")
async def get_inspection_config(db: AsyncSession = Depends(get_db)) -> object:
    return success_response(data=await read_config(db))


@router.put("/inspections/config", summary="保存设施巡查台账绑定")
async def put_inspection_config(
    body: InspectionConfigIn, db: AsyncSession = Depends(get_db)
) -> object:
    saved = await save_config(
        db,
        app_token=body.app_token,
        tables=[item.model_dump() for item in body.tables],
        recipients=(
            None
            if body.recipients is None
            else [item.model_dump() for item in body.recipients]
        ),
        notify_time=body.notify_time,
    )
    return success_response(data=saved)


@router.post("/inspections/resolve", summary="解析设施巡查多维表格链接")
async def post_inspection_resolve(
    body: InspectionResolveIn, db: AsyncSession = Depends(get_db)
) -> object:
    return success_response(data=await resolve_ledger_url(db, body.url))


@router.post("/inspections/test", summary="测试设施巡查台账绑定")
async def post_inspection_test(db: AsyncSession = Depends(get_db)) -> object:
    return success_response(data=await test_config(db))


@router.post("/inspections/sync", summary="把设施巡查台账同步到本地")
async def post_inspection_sync(db: AsyncSession = Depends(get_db)) -> object:
    return success_response(data=await sync_ledger(db))


@router.get("/inspections/tabs", summary="设施巡查车间页签")
async def get_inspection_tabs(db: AsyncSession = Depends(get_db)) -> object:
    return success_response(data=await list_tabs(db))


@router.get("/inspections/records", summary="设施巡查记录")
async def get_inspection_records(
    table_id: str = Query(min_length=1),
    db: AsyncSession = Depends(get_db),
) -> object:
    return success_response(data=await list_records(db, table_id))


@router.get("/inspections/series", summary="设施巡查位置曲线")
async def get_inspection_series(
    table_id: str = Query(min_length=1),
    db: AsyncSession = Depends(get_db),
) -> object:
    return success_response(data=await list_series(db, table_id))


@router.get("/inspections/analysis", summary="设施巡查异常分析")
async def get_inspection_analysis(
    table_id: str = Query(min_length=1),
    explain: bool = False,
    db: AsyncSession = Depends(get_db),
) -> object:
    return success_response(data=await list_analysis(db, table_id, explain=explain))


@router.get("/inspections/notifications", summary="设施巡查异常通知")
async def get_inspection_notifications(
    table_id: str = Query(min_length=1),
    begin: date | None = Query(default=None),
    end: date | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
) -> object:
    return success_response(
        data=await list_notifications(db, table_id=table_id, begin=begin, end=end)
    )
