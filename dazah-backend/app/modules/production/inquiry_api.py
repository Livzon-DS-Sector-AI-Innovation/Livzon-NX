"""Scoped API for private production dialogue."""

from typing import Any
from uuid import UUID

from fastapi import Depends, HTTPException, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.response import success_response
from app.modules.production import inquiry_service as service
from app.modules.production import insight_service as insights
from app.modules.production.inquiry_schemas import (
    InquiryAsk,
    InquiryDialogue,
    InquiryEdit,
    InquiryHeader,
    InquiryHistory,
    InquiryTransfer,
)
from app.modules.production.insight_schemas import Insight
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
    response: Response,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> insights.Access:
    if not current_user:
        raise HTTPException(401, "请先登录")
    allowed: set[str] = set()
    if request.method == "GET":
        allowed = {"before"} if "thread_id" in request.path_params else {"page"}
        if request.url.path.endswith("/export"):
            allowed = {"sequence"}
    elif request.method == "DELETE":
        allowed = {"revision"}
    if set(request.query_params) - allowed:
        raise HTTPException(422, "不支持该查询参数")
    response.headers["Cache-Control"] = "private, no-store"
    return await insights.access(db, current_user, resolve(workshop, product))


@router.get(
    "", summary="我的问数对话", response_model=ApiResponseEnvelope[InquiryHistory]
)
async def history(
    page: int = Query(1, ge=1, le=100000),
    auth: insights.Access = Depends(authorized),
    db: AsyncSession = Depends(get_db),
) -> Any:
    result = await service.history(db, auth, page)
    return success_response(data=result.model_dump(mode="json"))


@router.post(
    "/ask",
    summary="查询授权的 产品台账",
    response_model=ApiResponseEnvelope[InquiryDialogue],
)
async def ask(
    body: InquiryAsk,
    auth: insights.Access = Depends(authorized),
    db: AsyncSession = Depends(get_db),
) -> Any:
    result = await service.ask(db, auth, body)
    return success_response(data=result.model_dump(mode="json"))


@router.get(
    "/{thread_id}",
    summary="查看个人问答历史",
    response_model=ApiResponseEnvelope[InquiryDialogue],
)
async def dialogue(
    thread_id: UUID,
    before: int | None = Query(None, ge=1),
    auth: insights.Access = Depends(authorized),
    db: AsyncSession = Depends(get_db),
) -> Any:
    result = await service.dialogue(db, auth, thread_id, before)
    return success_response(data=result.model_dump(mode="json"))


@router.patch(
    "/{thread_id}",
    summary="重命名问数对话",
    response_model=ApiResponseEnvelope[InquiryHeader],
)
async def rename(
    thread_id: UUID,
    body: InquiryEdit,
    auth: insights.Access = Depends(authorized),
    db: AsyncSession = Depends(get_db),
) -> Any:
    result = await service.edit(db, auth, thread_id, body.revision, body)
    return success_response(data=result.model_dump(mode="json"))


@router.delete(
    "/{thread_id}",
    summary="移除个人问数对话",
    response_model=ApiResponseEnvelope[InquiryHeader],
)
async def remove(
    thread_id: UUID,
    revision: int = Query(ge=1),
    auth: insights.Access = Depends(authorized),
    db: AsyncSession = Depends(get_db),
) -> Any:
    result = await service.edit(db, auth, thread_id, revision, None)
    return success_response(data=result.model_dump(mode="json"))


@router.post(
    "/{thread_id}/review",
    summary="将登记产量转入人工核查",
    response_model=ApiResponseEnvelope[Insight],
)
async def transfer(
    thread_id: UUID,
    body: InquiryTransfer,
    auth: insights.Access = Depends(authorized),
    db: AsyncSession = Depends(get_db),
) -> Any:
    result = await service.transfer(db, auth, thread_id, body)
    return success_response(data=result.model_dump(mode="json"))


@router.get("/{thread_id}/export", summary="导出本次问数快照")
async def export(
    thread_id: UUID,
    sequence: int = Query(ge=1),
    auth: insights.Access = Depends(authorized),
    db: AsyncSession = Depends(get_db),
) -> Response:
    data = await service.export(db, auth, thread_id, sequence)
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": (
                "attachment; filename="
                f"{auth.scope.product}-{auth.scope.workshop}-query.xlsx"
            ),
            "Cache-Control": "private, no-store",
        },
    )
