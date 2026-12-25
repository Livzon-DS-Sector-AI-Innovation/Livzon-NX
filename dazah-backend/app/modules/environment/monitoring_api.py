from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.exceptions import AppException
from app.core.response import success_response
from app.modules.environment.monitoring_investigation import list_notifications
from app.modules.environment.monitoring_store import list_local_stations, local_readings
from app.modules.environment.monitoring_sync import (
    backfill_minute_day,
    upstream_service,
)
from app.modules.environment.monitoring_trend import Period, load_trend

router = APIRouter()


@router.get("/monitoring/stations", summary="污染源监测站点")
async def list_monitoring_stations(
    db: AsyncSession = Depends(get_db),
) -> object:
    stations = await list_local_stations(db)
    return success_response(data=[item.model_dump() for item in stations])


@router.get("/monitoring/readings", summary="污染源监测历史")
async def list_monitoring_readings(
    mn: str = Query(min_length=1),
    granularity: Literal["realtime", "minute", "hour", "day"] = Query(),
    begin: str | None = Query(default=None),
    end: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
) -> object:
    if granularity != "realtime" and (not begin or not end):
        raise AppException(status_code=422, message="请填写开始时间和结束时间")
    readings = await local_readings(
        db, mn=mn, granularity=granularity, begin=begin, end=end
    )
    return success_response(data=readings.model_dump())


@router.get("/monitoring/notifications", summary="污染源监测异常通知")
async def list_monitoring_notifications(
    mn: str = Query(min_length=1),
    begin: date | None = Query(default=None),
    end: date | None = Query(default=None),
    history: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
) -> object:
    return success_response(
        data=await list_notifications(db, mn=mn, begin=begin, end=end, history=history)
    )


@router.get("/monitoring/trend", summary="污染源监测折线")
async def monitoring_trend(
    mn: str = Query(min_length=1),
    period: Period = Query(default="day"),
    explain: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
) -> object:
    return success_response(
        data=await load_trend(db, mn=mn, period=period, explain=explain)
    )


@router.post("/monitoring/backfill", summary="补录一天分钟数据")
async def backfill_monitoring_day(
    mn: str = Query(min_length=1),
    day: str = Query(min_length=10, max_length=10),
    db: AsyncSession = Depends(get_db),
) -> object:
    saved = await backfill_minute_day(db, await upstream_service(db), mn=mn, day=day)
    await db.commit()
    return success_response(data={"saved": saved})
