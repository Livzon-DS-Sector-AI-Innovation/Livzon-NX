from fastapi import APIRouter, BackgroundTasks, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.response import success_response
from app.modules.environment.monitoring_sync import (
    begin_history_pull,
    read_history_pull,
    run_history_pull,
)
from app.modules.environment.settings_service import (
    read_settings,
    save_settings,
    search_users,
    test_settings,
)

router = APIRouter()


class RecipientIn(BaseModel):
    station_mn: str
    feishu_open_id: str
    display_name: str


class SettingsIn(BaseModel):
    app_id: str = ""
    app_secret: str = ""
    monitoring_base_url: str = ""
    monitoring_login: str = ""
    monitoring_password: str = ""
    anomaly_ratio: float = 1.5
    trend_points: int = 3
    recipients: list[RecipientIn] = Field(default_factory=list)


@router.get("/settings", summary="读取环保飞书设置")
async def get_environment_settings(db: AsyncSession = Depends(get_db)) -> object:
    return success_response(data=await read_settings(db))


@router.put("/settings", summary="保存环保飞书设置")
async def put_environment_settings(
    body: SettingsIn,
    db: AsyncSession = Depends(get_db),
) -> object:
    saved = await save_settings(
        db,
        app_id=body.app_id,
        app_secret=body.app_secret,
        monitoring_base_url=body.monitoring_base_url,
        monitoring_login=body.monitoring_login,
        monitoring_password=body.monitoring_password,
        anomaly_ratio=body.anomaly_ratio,
        trend_points=body.trend_points,
        recipients=[item.model_dump() for item in body.recipients],
    )
    return success_response(data=saved)


@router.get("/settings/pull", summary="读取监测历史拉取进度")
async def read_environment_pull(db: AsyncSession = Depends(get_db)) -> object:
    return success_response(data=await read_history_pull(db))


@router.post("/settings/pull", summary="按已保存配置拉取监测历史")
async def pull_environment_monitoring(
    background: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
) -> object:
    snapshot = await begin_history_pull(db)
    background.add_task(run_history_pull)
    return success_response(data=snapshot)


@router.post("/settings/test", summary="测试环保飞书连接")
async def test_environment_settings(db: AsyncSession = Depends(get_db)) -> object:
    return success_response(data=await test_settings(db))


@router.get("/settings/users", summary="搜索可通知的系统用户")
async def search_environment_users(
    keyword: str = Query(default=""),
    db: AsyncSession = Depends(get_db),
) -> object:
    return success_response(data=await search_users(db, keyword))
