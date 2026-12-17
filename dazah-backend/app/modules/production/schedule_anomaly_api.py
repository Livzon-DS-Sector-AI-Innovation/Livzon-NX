"""排产异常记录 API。

按发生日期人工登记计划外的变化（延后/减批/补种/染菌/其他）：查询、登记、修改、作废与导出；
另有按日期汇总（当天的排产安排、换表变动、异常登记与状态）的查询与导出。
异常记录和生产概览独立授权：查询需 query，登记/修改/作废需 operate，导出独立授权；
可从异常记录页或生产概览页调用，产品可见范围按页面授权校验（scope_adapter=production.plan）。
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal
from urllib.parse import quote

from fastapi import Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.response import paginated_response, success_response
from app.modules.production import (
    schedule_anomaly_service,
    schedule_daily_service,
    schedule_todo_service,
    schedule_tracking,
)
from app.modules.production.production_stage_access import overview_product_stages
from app.modules.production.schedule_anomaly_models import ScheduleAnomalyRecord
from app.modules.production.schedule_anomaly_service import (
    AnomalyStateError,
    AnomalyValidationError,
)
from app.modules.production.schedule_todo_api import ScheduleTodoMissing
from app.platform.identity.data_scope import current_page_visible_sections
from app.platform.identity.deps import CurrentUser
from app.platform.identity.page_permissions import PagePermissionService
from app.shared.module_api import create_module_router
from app.shared.module_registry import MODULES_BY_CODE
from app.shared.schemas import ApiResponseEnvelope

router = create_module_router(MODULES_BY_CODE["production"])

_BEIJING_TZ = timezone(timedelta(hours=8))


def _beijing_today() -> date:
    """ "今天"按北京时间算：汇总据此判断哪些安排日已经过去。"""
    return datetime.now(_BEIJING_TZ).date()


class ScheduleAnomalyBody(BaseModel):
    """排产异常登记体。

    以发生日期为主，批号、罐号、阶段选填；空白值由服务层校验并转业务 400。
    """

    product_code: str = Field("FA", min_length=1, max_length=32)
    batch_no: str | None = Field(None, max_length=64, description="批号（选填）")
    tank_no: str | None = Field(None, max_length=64, description="罐号（选填）")
    stage: str | None = Field(
        None, max_length=16, description="阶段（选填）：seed/ferment/turn/dump"
    )
    anomaly_type: str = Field(..., min_length=1, max_length=24, description="异常类型")
    event_date: date = Field(..., description="异常发生日期")
    reason: str = Field(..., max_length=255, description="原因（必填）")
    remark: str | None = Field(None, max_length=255, description="备注（选填）")
    note_key: str | None = Field(
        None,
        max_length=64,
        description="来源备注标识：从待确认的减批备注登记时带上，该备注即算已确认",
    )


class ScheduleAnomalyUpdateBody(BaseModel):
    """排产异常修改体：产品不可改，其余字段整体替换。"""

    batch_no: str | None = Field(None, max_length=64, description="批号（选填）")
    tank_no: str | None = Field(None, max_length=64, description="罐号（选填）")
    stage: str | None = Field(
        None, max_length=16, description="阶段（选填）：seed/ferment/turn/dump"
    )
    anomaly_type: str = Field(..., min_length=1, max_length=24, description="异常类型")
    event_date: date = Field(..., description="异常发生日期")
    reason: str = Field(..., max_length=255, description="原因（必填）")
    remark: str | None = Field(None, max_length=255, description="备注（选填）")


class ScheduleAnomalyVoidBody(BaseModel):
    """排产异常作废体：必须填写作废原因。"""

    void_reason: str = Field(
        ..., min_length=1, max_length=255, description="作废原因（必填）"
    )


class ScheduleAnomalyItem(BaseModel):
    """排产异常记录的响应结构（统一响应 data 的业务 payload）。"""

    id: str
    product_code: str
    batch_no: str | None
    tank_no: str | None
    stage: str | None
    stage_label: str | None
    anomaly_type: str
    anomaly_type_label: str
    event_date: str | None
    reason: str
    remark: str | None
    created_by_name: str | None
    updated_by_name: str | None
    voided_at: str | None
    void_reason: str | None
    created_at: str | None
    updated_at: str | None


class ScheduleDailyEvent(BaseModel):
    """按日期汇总里的一条安排；change_kind 非空表示这条安排有变动。"""

    stage: str
    stage_label: str
    batch_no: str
    tank_no: str | None
    planned_time: str | None = Field(None, description="安排时刻 HH:MM；只有日期时为空")
    change_kind: str | None = Field(
        None, description="added（新加）/moved（当天调整）/removed（已取消）/null"
    )
    change_label: str | None
    moved_from: str | None = Field(None, description="从哪天挪来（MM-DD HH:MM）")
    actual_inoculated_at: str | None
    actual_dumped_at: str | None
    actual_missing: bool = Field(
        False, description="进发酵罐的安排日已过，却没有实际记录"
    )
    yield_kg: float | None


class ScheduleDailyChange(BaseModel):
    """按日期汇总里的一条排产变动。"""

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
    explained: bool = Field(False, description="已被异常登记说明")
    restored: bool = Field(False, description="先减后又加回，排产等于没变")
    dismissed: bool = Field(False, description="排产员标记了不用处理，不再提示补录")
    recorded_at: str | None = Field(None, description="产生该变动的换表时间")
    recorded_by_name: str | None = Field(None, description="换表人")


class ScheduleTrackingStep(BaseModel):
    stage: Literal["seed", "seed2", "ferment", "turn", "dump"]
    stage_label: str
    batch_no: str
    date: str
    planned_time: str | None
    tank_no: str | None


class ScheduleTrackingBatch(BaseModel):
    actual_tanks: list[str] | None = None
    source_kg: float | None = None
    source_date: str | None = None
    yield_source: str | None = None
    review_reason: str | None = None
    data_status: str | None = None
    batch_no: str
    members: list[str]
    events: list[ScheduleTrackingStep]
    inoculated_at: str | None
    dumped_at: str | None
    yield_kg: float | None
    changes: list[ScheduleDailyChange]
    anomalies: list[ScheduleAnomalyItem]
    missing: list[ScheduleTodoMissing]


class ScheduleActualEvent(BaseModel):
    batch_no: str
    stage: Literal["ferment", "dump"]
    at: str
    yield_kg: float | None


class ScheduleDailyDay(BaseModel):
    """一天一行：日期、状态、安排、变动、异常登记。"""

    date: str
    status: str
    status_label: str
    actuals: list[ScheduleActualEvent]
    missing: list[ScheduleTodoMissing]
    events: list[ScheduleDailyEvent]
    changes: list[ScheduleDailyChange]
    anomalies: list[ScheduleAnomalyItem]


class ScheduleDailySummary(BaseModel):
    status_counts: dict[str, int]
    pending_days: int
    change_count: int
    anomaly_count: int


class ScheduleDailyPayload(BaseModel):
    """按日期汇总的响应结构。"""

    product_code: str
    date_from: str
    date_to: str
    plan_uploaded_at: str | None = Field(
        None, description="当前排产（最新存档）的换表时间"
    )
    batches: list[ScheduleTrackingBatch]
    days: list[ScheduleDailyDay]
    summary: ScheduleDailySummary


def _require_visible_product(product_code: str) -> None:
    """页面授权限定了可见产品时，只能读写这些产品的异常记录。"""
    sections = current_page_visible_sections.get()
    if sections is not None and product_code not in sections:
        raise HTTPException(403, "未获授权访问该产品的异常记录")


def _item(
    record: ScheduleAnomalyRecord,
    *,
    created_by_name: str | None = None,
    updated_by_name: str | None = None,
) -> ScheduleAnomalyItem:
    return ScheduleAnomalyItem.model_validate(
        schedule_anomaly_service.serialize_anomaly(
            record,
            created_by_name=created_by_name,
            updated_by_name=updated_by_name,
        )
    )


async def _load_visible_anomaly(
    db: AsyncSession, anomaly_id: uuid.UUID
) -> ScheduleAnomalyRecord:
    """取未删除的异常记录，并按页面授权校验其产品可见范围。"""
    record = await schedule_anomaly_service.get_anomaly(db, anomaly_id)
    if record is None:
        raise HTTPException(status_code=404, detail="异常记录不存在")
    _require_visible_product(record.product_code)
    return record


@router.get("/schedule-anomalies", summary="排产异常记录列表")
async def list_schedule_anomalies(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    product: str = Query("FA", min_length=1, max_length=32, description="产品代码"),
    batch_no: str | None = Query(None, max_length=64, description="按批号筛选"),
    anomaly_type: str | None = Query(None, max_length=24, description="按异常类型筛选"),
    date_from: date | None = Query(None, description="发生日期起（含）"),
    date_to: date | None = Query(None, description="发生日期止（含）"),
    include_voided: bool = Query(False, description="是否包含已作废记录"),
) -> Any:
    _require_visible_product(product)
    if anomaly_type and anomaly_type not in schedule_anomaly_service.ANOMALY_TYPES:
        raise HTTPException(status_code=400, detail="不支持的异常类型")
    items, total = await schedule_anomaly_service.list_anomalies(
        db,
        product_code=product,
        batch_no=batch_no,
        anomaly_type=anomaly_type,
        date_from=date_from,
        date_to=date_to,
        include_voided=include_voided,
        page=page,
        page_size=page_size,
    )
    return paginated_response(
        [
            _item(
                row.record,
                created_by_name=row.created_by_name,
                updated_by_name=row.updated_by_name,
            ).model_dump()
            for row in items
        ],
        page=page,
        page_size=page_size,
        total=total,
    )


@router.get("/schedule-anomalies/export", summary="导出排产异常记录 Excel")
async def export_schedule_anomalies(
    db: AsyncSession = Depends(get_db),
    product: str = Query("FA", min_length=1, max_length=32, description="产品代码"),
    batch_no: str | None = Query(None, max_length=64, description="按批号筛选"),
    anomaly_type: str | None = Query(None, max_length=24, description="按异常类型筛选"),
    date_from: date | None = Query(None, description="发生日期起（含）"),
    date_to: date | None = Query(None, description="发生日期止（含）"),
    include_voided: bool = Query(False, description="是否包含已作废记录"),
) -> Response:
    _require_visible_product(product)
    if anomaly_type and anomaly_type not in schedule_anomaly_service.ANOMALY_TYPES:
        raise HTTPException(status_code=400, detail="不支持的异常类型")
    rows = await schedule_anomaly_service.list_anomalies_for_export(
        db,
        product_code=product,
        batch_no=batch_no,
        anomaly_type=anomaly_type,
        date_from=date_from,
        date_to=date_to,
        include_voided=include_voided,
    )
    content = schedule_anomaly_service.build_anomalies_workbook(rows)
    filename = f"排产异常记录_{product}_{date.today().strftime('%Y%m%d')}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            # 中文文件名按 RFC 5987 编码，避免浏览器端乱码
            "Content-Disposition": (f"attachment; filename*=UTF-8''{quote(filename)}")
        },
    )


def _check_daily_range(
    product: str, date_from: date | None, date_to: date | None, tank_no: str = ""
) -> None:
    """按日期汇总的入参检查：产品可见范围、日期先后与跨度上限。"""
    _require_visible_product(product)
    if date_from is None and date_to is None:
        return
    if date_from is None or date_to is None:
        raise HTTPException(422, "请同时填写开始和结束日期，或清空日期范围")
    if date_from > date_to:
        raise HTTPException(status_code=400, detail="开始日期不能晚于结束日期")
    if (
        not tank_no
        and (date_to - date_from).days + 1 > schedule_daily_service.MAX_RANGE_DAYS
    ):
        raise HTTPException(
            status_code=400,
            detail=f"一次最多查询 {schedule_daily_service.MAX_RANGE_DAYS} 天",
        )


async def _can_read_batch_actuals(
    db: AsyncSession,
    user: CurrentUser,
    product: str,
) -> bool:
    """批次实绩沿用生产概览的产品范围和发酵工段读权限。"""
    if user is None:
        return False
    if user.role == "admin":
        return True
    grants = await PagePermissionService().effective_grants(db, user=user)
    return overview_product_stages(grants, product)[0]


async def _tracking_summary(
    db: AsyncSession = Depends(get_db),
    product: str = Query("FA", min_length=1, max_length=32),
    date_from: date | None = Query(None),
    date_to: date | None = Query(None),
    batch_no: str = Query("", max_length=64),
    tank_no: str = Query(
        "", max_length=64, description="按完整罐号筛选；单查罐号可不填日期"
    ),
    seed_tank_no: str = Query("", max_length=64, description="一级或二级种子罐号"),
    ferment_tank_no: str = Query("", max_length=64, description="发酵、倒罐或放罐罐号"),
    data_status: Literal["", "待核对", "产量缺失", "已关联", "仅有实绩", "待录入"] = "",
    only_pending: bool = False,
    hide_blank: bool = False,
    current_user: CurrentUser = None,
) -> dict[str, Any]:
    tank_filter = tank_no.strip() or seed_tank_no.strip() or ferment_tank_no.strip()
    _check_daily_range(product, date_from, date_to, tank_filter)
    today = _beijing_today()
    summary = await schedule_daily_service.build_daily_summary(
        db,
        product_code=product,
        date_from=date_from,
        date_to=date_to,
        today=today,
        include_actuals=await _can_read_batch_actuals(db, current_user, product),
        tank_history=bool(tank_filter),
    )
    missing = []
    if (
        date_to is None
        or date_to
        >= today - timedelta(days=schedule_todo_service.MISSING_LOOKBACK_DAYS)
    ) and (date_from is None or date_from < today):
        missing = await schedule_todo_service.list_missing_inoculations(
            db, product_code=product, today=today
        )
    schedule_tracking.filter_tracking(
        summary,
        missing,
        batch_no=batch_no,
        tank_no=tank_no,
        seed_tank_no=seed_tank_no,
        ferment_tank_no=ferment_tank_no,
        only_pending=only_pending,
        data_status=data_status,
        hide_blank=hide_blank,
    )
    return summary


@router.get(
    "/schedule-anomalies/daily",
    summary="批次跟踪与按日期汇总",
    response_model=ApiResponseEnvelope[ScheduleDailyPayload],
)
async def daily_schedule_anomalies(
    summary: dict[str, Any] = Depends(_tracking_summary),
) -> Any:
    return success_response(
        data=ScheduleDailyPayload.model_validate(summary).model_dump()
    )


@router.get(
    "/schedule-anomalies/daily/export", summary="导出批次跟踪或按日期汇总 Excel"
)
async def export_daily_schedule_anomalies(
    summary: dict[str, Any] = Depends(_tracking_summary),
    view: Literal["daily", "batch"] = "daily",
) -> Response:
    product = summary["product_code"]
    if view == "batch":
        label = "按批次跟踪"
        content = schedule_daily_service.build_batch_workbook(
            summary["batches"], has_turn=product in {"MV", "LV"}
        )
    else:
        label = "排产按日期汇总"
        content = schedule_daily_service.build_daily_workbook(summary["days"])
    start, end = (summary[key].replace("-", "") for key in ("date_from", "date_to"))
    filename = f"{label}_{product}_{start}_{end}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"
        },
    )


@router.post("/schedule-anomalies", summary="登记排产异常")
async def create_schedule_anomaly(
    body: ScheduleAnomalyBody,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = None,
) -> Any:
    _require_visible_product(body.product_code)
    try:
        record = await schedule_anomaly_service.create_anomaly(
            db,
            product_code=body.product_code,
            batch_no=body.batch_no,
            tank_no=body.tank_no,
            stage=body.stage,
            anomaly_type=body.anomaly_type,
            event_date=body.event_date,
            reason=body.reason,
            remark=body.remark,
            note_key=body.note_key,
            created_by=current_user.id if current_user else None,
        )
    except AnomalyValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await db.commit()
    await db.refresh(record)
    return success_response(
        data=_item(record).model_dump(),
        message="异常已登记",
    )


@router.patch("/schedule-anomalies/{anomaly_id}", summary="修改排产异常")
async def update_schedule_anomaly(
    anomaly_id: uuid.UUID,
    body: ScheduleAnomalyUpdateBody,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = None,
) -> Any:
    record = await _load_visible_anomaly(db, anomaly_id)
    try:
        record = await schedule_anomaly_service.update_anomaly(
            db,
            record,
            batch_no=body.batch_no,
            tank_no=body.tank_no,
            stage=body.stage,
            anomaly_type=body.anomaly_type,
            event_date=body.event_date,
            reason=body.reason,
            remark=body.remark,
            updated_by=current_user.id if current_user else None,
        )
    except AnomalyValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AnomalyStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await db.commit()
    await db.refresh(record)
    named = await schedule_anomaly_service.load_anomaly_names(db, record)
    return success_response(
        data=_item(
            record,
            created_by_name=named.created_by_name,
            updated_by_name=named.updated_by_name,
        ).model_dump(),
        message="异常已更新",
    )


@router.post("/schedule-anomalies/{anomaly_id}/void", summary="作废排产异常")
async def void_schedule_anomaly(
    anomaly_id: uuid.UUID,
    body: ScheduleAnomalyVoidBody,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = None,
) -> Any:
    """作废保留记录与作废原因，不做物理删除；已作废记录不能重复作废。"""
    record = await _load_visible_anomaly(db, anomaly_id)
    try:
        record = await schedule_anomaly_service.void_anomaly(
            db,
            record,
            void_reason=body.void_reason,
            updated_by=current_user.id if current_user else None,
        )
    except AnomalyValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AnomalyStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await db.commit()
    await db.refresh(record)
    named = await schedule_anomaly_service.load_anomaly_names(db, record)
    return success_response(
        data=_item(
            record,
            created_by_name=named.created_by_name,
            updated_by_name=named.updated_by_name,
        ).model_dump(),
        message="异常已作废",
    )
