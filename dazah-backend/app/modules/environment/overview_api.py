from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.response import success_response
from app.modules.environment.overview import load_overview

router = APIRouter()


@router.get("/overview", summary="环保首页汇总")
async def environment_overview(db: AsyncSession = Depends(get_db)) -> object:
    return success_response(data=await load_overview(db))
