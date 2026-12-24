"""生产异常分析。"""

from typing import Any

from fastapi import Depends, HTTPException, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.response import success_response
from app.modules.production import insight_service as service
from app.modules.production.insight_schemas import (
    AnalysisResult,
    AnalyzeRequest,
    Insight,
    Reference,
    ReviewRequest,
    Workbench,
)
from app.modules.production.insight_scope import resolve
from app.platform.identity.deps import CurrentUser
from app.shared.module_api import create_module_router
from app.shared.module_registry import MODULES_BY_CODE
from app.shared.schemas import ApiResponseEnvelope

router = create_module_router(MODULES_BY_CODE["production"])


async def authorized(
    workshop: str,
    product: str,
    request: Request,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> service.Access:
    if current_user is None:
        raise HTTPException(401, "请先登录")
    allowed = (
        {"page", "library_page", "current_page"} if request.method == "GET" else set()
    )
    if request.url.path.endswith("/export"):
        allowed = {"digest", "revision"}
    if set(request.query_params) - allowed:
        raise HTTPException(422, "不支持该查询参数")
    return await service.access(db, current_user, resolve(workshop, product))


@router.get(
    "",
    summary="生产分析、核查记录和经验库",
    response_model=ApiResponseEnvelope[Workbench],
)
async def list_insights(
    page: int = Query(1, ge=1, le=100000),
    library_page: int = Query(1, ge=1, le=100000),
    current_page: int = Query(1, ge=1, le=100000),
    auth: service.Access = Depends(authorized),
    db: AsyncSession = Depends(get_db),
) -> Any:
    result = await service.workbench(db, auth, page, library_page, current_page)
    return success_response(data=result.model_dump(mode="json"))


@router.post(
    "/analyze",
    summary="依据当前事项生成分析或追问",
    response_model=ApiResponseEnvelope[AnalysisResult],
)
async def analyze(
    body: AnalyzeRequest,
    auth: service.Access = Depends(authorized),
    db: AsyncSession = Depends(get_db),
) -> Any:
    result = await service.analyze(db, auth, body)
    return success_response(data=result.model_dump(mode="json"))


@router.post(
    "/review", summary="保存人工核查", response_model=ApiResponseEnvelope[Insight]
)
async def review(
    body: ReviewRequest,
    auth: service.Access = Depends(authorized),
    db: AsyncSession = Depends(get_db),
) -> Any:
    result = await service.review(db, auth, body)
    return success_response(data=result.model_dump(mode="json"))


@router.post(
    "/approve", summary="复核生产经验入库", response_model=ApiResponseEnvelope[Insight]
)
async def approve(
    body: Reference,
    auth: service.Access = Depends(authorized),
    db: AsyncSession = Depends(get_db),
) -> Any:
    result = await service.approve(db, auth, body)
    return success_response(data=result.model_dump(mode="json"))


@router.get("/export", summary="导出单项分析记录")
async def export(
    digest: str = Query(pattern="^[a-f0-9]{64}$"),
    revision: int = Query(ge=1),
    auth: service.Access = Depends(authorized),
    db: AsyncSession = Depends(get_db),
) -> Response:
    data = await service.export(db, auth, Reference(digest=digest, revision=revision))
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": (
                "attachment; filename="
                f"{auth.scope.product}-{auth.scope.workshop}-analysis.xlsx"
            ),
            "Cache-Control": "private, no-store",
        },
    )
