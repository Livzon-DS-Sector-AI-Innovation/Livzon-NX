"""Regulatory notification reconciliation from the registration settings page."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import RequiredUser
from app.core.response import success_response
from app.modules.regulatory_tracker.schemas.notification import (
    RegulatoryNotificationDispatchReviewPage,
    RegulatoryNotificationReviewConflict,
    RegulatoryNotificationReviewInput,
    RegulatoryNotificationReviewResult,
)
from app.modules.regulatory_tracker.services.notification_review import (
    list_dispatch_reviews,
    review_dispatch,
)
from app.shared.schemas import ApiResponseEnvelope

router = APIRouter()


@router.get(
    "",
    summary="查询法规通知待核对批次和核对记录",
    response_model=ApiResponseEnvelope[RegulatoryNotificationDispatchReviewPage],
)
async def list_regulatory_notification_dispatches(
    _actor: RequiredUser,
    status: Literal["pending", "reviewed"] = "pending",
    page: int = Query(1, ge=1, le=1_000_000),
    page_size: int = Query(20, ge=1, le=50),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    result = await list_dispatch_reviews(
        db, reviewed=status == "reviewed", page=page, page_size=page_size,
    )
    return success_response(data=result)


@router.post(
    "/{dispatch_id}/review",
    summary="记录法规通知发送核对结果",
    response_model=ApiResponseEnvelope[RegulatoryNotificationReviewResult],
    responses={409: {"model": RegulatoryNotificationReviewConflict}},
)
async def review_regulatory_notification_dispatch(
    dispatch_id: UUID,
    data: RegulatoryNotificationReviewInput,
    actor: RequiredUser,
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    result = await review_dispatch(
        db, dispatch_id, data, actor_id=actor.id, actor_name=actor.name,
    )
    return success_response(message="法规通知核对结果已记录", data=result)
