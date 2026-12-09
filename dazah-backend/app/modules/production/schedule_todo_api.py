"""排产待处理事项 API。

把"要人处理的事"集中给前端：待确认的减批备注、待处理的排产变动、待补录的进罐。
查询需 query；忽略 / 恢复备注、标记 / 撤销"不用处理"需 operate。
可从异常记录页或生产概览页调用，产品可见范围按页面授权校验（scope_adapter=production.plan）。
处理过的不再出现：备注登记成异常或忽略后消失，变动登记原因或标记不用处理后消失。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.response import success_response
from app.modules.production import schedule_todo_service
from app.modules.production.schedule_todo_service import (
    TodoNotFoundError,
    TodoValidationError,
)
from app.platform.identity.data_scope import current_page_visible_sections
from app.platform.identity.deps import CurrentUser
from app.shared.module_api import create_module_router
from app.shared.module_registry import MODULES_BY_CODE

router = create_module_router(MODULES_BY_CODE["production"])

_BEIJING_TZ = timezone(timedelta(hours=8))


def _require_visible_product(product_code: str) -> None:
    """页面授权限定了可见产品时，只能读写这些产品的待处理事项。"""
    sections = current_page_visible_sections.get()
    if sections is not None and product_code not in sections:
        raise HTTPException(403, "未获授权访问该产品的待处理事项")


class ScheduleNoteDismissBody(BaseModel):
    """忽略一条减批备注：标识与原文都来自待处理事项列表。"""

    product_code: str = Field("FA", min_length=1, max_length=32)
    note_key: str = Field(..., min_length=1, max_length=64, description="备注标识")
    text: str = Field(..., min_length=1, max_length=255, description="备注原文")


class ScheduleTodoDraft(BaseModel):
    """一条待确认的减批备注（落在某一天）；status 为待确认或已忽略。"""

    note_key: str
    text: str
    event_date: str | None = Field(None, description="备注里读出的日期；读不出为空")
    tank_no: str | None
    stage: str | None
    stage_label: str | None
    cut_count: int | None = Field(None, description="这一天减了几批；分不清时为空")
    status: str
    status_label: str


class ScheduleTodoChange(BaseModel):
    """一处待处理的排产变动；repeat 是同一天同一批合计几处。"""

    id: str
    event_date: str
    stage: str
    stage_label: str
    batch_no: str
    tank_no: str | None
    change_kind: str
    change_label: str
    new_tank_no: str | None
    old_at: str | None
    new_at: str | None
    repeat: int
    recorded_at: str | None = Field(None, description="产生该变动的换表时间")
    recorded_by_name: str | None = Field(None, description="换表人；自动同步为空")
    source_label: str = Field("自动同步", description="换表人姓名或「自动同步」")


class ScheduleTodoMissing(BaseModel):
    """一批安排了进发酵罐、日子过完却没有实际记录也没登记原因的批次。"""

    event_date: str
    batch_no: str
    tank_no: str | None
    planned_time: str | None


class ScheduleTodoSummary(BaseModel):
    draft_count: int
    dismissed_draft_count: int
    change_count: int
    missing_count: int


class ScheduleTodoPayload(BaseModel):
    """待处理事项的响应结构。"""

    product_code: str
    drafts: list[ScheduleTodoDraft]
    changes: list[ScheduleTodoChange]
    missing: list[ScheduleTodoMissing]
    summary: ScheduleTodoSummary


@router.get("/schedule-todos", summary="排产待处理事项（备注 / 变动 / 进罐）")
async def list_schedule_todos(
    db: AsyncSession = Depends(get_db),
    product: str = Query("FA", min_length=1, max_length=32, description="产品代码"),
) -> Any:
    """当前产品的待确认减批备注、待补录原因的排产变动、待补录的进罐。"""
    _require_visible_product(product)
    today = datetime.now(_BEIJING_TZ).date()
    summary = await schedule_todo_service.build_todos(
        db, product_code=product, today=today
    )
    return success_response(
        data=ScheduleTodoPayload.model_validate(summary).model_dump()
    )


@router.post("/schedule-todos/notes/dismiss", summary="忽略一条减批备注")
async def dismiss_schedule_note(
    body: ScheduleNoteDismissBody,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = None,
) -> Any:
    """忽略后同一条备注不再出现在待确认里；可从已忽略列表恢复。"""
    _require_visible_product(body.product_code)
    try:
        await schedule_todo_service.dismiss_note(
            db,
            product_code=body.product_code,
            key=body.note_key,
            text=body.text,
            user_id=current_user.id if current_user else None,
        )
    except TodoValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await db.commit()
    return success_response(data=None, message="已忽略该备注")


@router.post(
    "/schedule-todos/notes/{note_key}/restore", summary="把忽略的备注放回待确认"
)
async def restore_schedule_note(
    note_key: str,
    db: AsyncSession = Depends(get_db),
    product: str = Query("FA", min_length=1, max_length=32, description="产品代码"),
) -> Any:
    _require_visible_product(product)
    try:
        await schedule_todo_service.restore_note(db, product_code=product, key=note_key)
    except TodoNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    await db.commit()
    return success_response(data=None, message="已恢复该备注")


@router.post(
    "/schedule-todos/changes/{change_id}/dismiss",
    summary="把一处排产变动标记为不用处理",
)
async def dismiss_schedule_change(
    change_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = None,
    product: str = Query("FA", min_length=1, max_length=32, description="产品代码"),
) -> Any:
    """标记后这处变动不再提示补录原因；排产记录与变动记录都原样保留。"""
    _require_visible_product(product)
    try:
        await schedule_todo_service.dismiss_change(
            db,
            product_code=product,
            change_id=change_id,
            user_id=current_user.id if current_user else None,
        )
    except TodoNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    await db.commit()
    return success_response(data=None, message="已标记为不用处理")


@router.post(
    "/schedule-todos/changes/{change_id}/restore", summary="撤销「不用处理」标记"
)
async def restore_schedule_change(
    change_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    product: str = Query("FA", min_length=1, max_length=32, description="产品代码"),
) -> Any:
    _require_visible_product(product)
    try:
        await schedule_todo_service.restore_change(
            db, product_code=product, change_id=change_id
        )
    except TodoNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TodoValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await db.commit()
    return success_response(data=None, message="已撤销标记")
