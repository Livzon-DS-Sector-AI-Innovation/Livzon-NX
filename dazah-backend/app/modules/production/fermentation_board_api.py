"""发酵车间生产实时看板 API（一期：计划驱动 + 检修标注）。

数据来源：最新排产 Excel 存档（当前扎帐周期块）推算罐状态/KPI/告警；
检修维护为人工标注，存储于 production.tank_maintenance。
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from datetime import time as datetime_time
from functools import partial
from typing import Any

from fastapi import Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.response import success_response
from app.modules.production import fermentation_board_service as board
from app.modules.production import (
    schedule_anomaly_service,
    schedule_batch_board,
    schedule_planned_events,
    schedule_todo_service,
)
from app.modules.production.fa450_feishu import (
    Fa450Connection,
    Fa450WorkbookSnapshot,
    read_snapshot,
    save_connection,
    set_workbook_schedule,
    sync_workbook,
)
from app.modules.production.lv_workbook import LV_WORKBOOK
from app.modules.production.mv_fermentation_detail import (
    MvFermentationDetails,
    read_statin_fermentation_details,
)
from app.modules.production.mv_integrity import update_mv_integrity
from app.modules.production.mv_integrity_models import (
    MvIntegrityUpdate,
    MvSourceLinkUpdate,
)
from app.modules.production.mv_workbook import MV_WORKBOOK
from app.modules.production.overview_visibility import (
    PRODUCT_NAMES,
    overview_visible_sections,
    require_overview_section,
)
from app.modules.production.production_stage_access import overview_product_stages
from app.modules.production.schedule_excel_models import ScheduleExcelArchive
from app.modules.production.workbook_runs import WorkbookSchedule
from app.platform.audit.service import record_audit_log
from app.platform.identity.data_scope import (
    current_page_actor,
    current_page_data_scope,
    current_page_key,
)
from app.platform.identity.deps import CurrentUser
from app.platform.identity.page_permissions import PagePermissionService
from app.shared.module_api import create_module_router
from app.shared.module_registry import MODULES_BY_CODE
from app.shared.schemas import ApiResponseEnvelope

router = create_module_router(MODULES_BY_CODE["production"])

# 排产表按北京时间排，容器默认 UTC，统一用北京时间比较
BEIJING_TZ = timezone(timedelta(hours=8))


class MaintenanceBody(BaseModel):
    tank_no: str = Field(..., min_length=1, max_length=32, description="罐号")
    reason: str = Field(..., min_length=1, max_length=255, description="检修原因")
    expected_recovery_date: date | None = Field(
        None, description="预计恢复日期（可选；供排产校验判定检修窗口）"
    )


class ProductionLineStatusBody(BaseModel):
    halted: bool = Field(..., description="是否停产中")
    reason: str = Field(
        ...,
        min_length=1,
        max_length=100,
        description="原因（必填：转产/检修/季节性停产/误操作等），写入停产时间线",
    )

    @field_validator("reason", mode="after")
    @classmethod
    def strip_reason(cls: Any, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("原因不能为空")
        return stripped


class BatchActualBody(BaseModel):
    expected_version: str | None = Field(None, min_length=1, max_length=128)
    batch_no: str = Field(..., min_length=1, max_length=64, description="批次号")
    dump_date: date | None = Field(None, description="放罐日期")
    inoculated_at: datetime | None = Field(None, description="实际移种时刻（分钟精度）")
    dumped_at: datetime | None = Field(None, description="实际放罐时刻（分钟精度）")
    yield_kg: float | None = Field(None, ge=0, description="放罐产量(kg)")
    extract_kg: float | None = Field(None, ge=0, description="提炼成品产量(kg)")
    remark: str | None = Field(None, max_length=255, description="备注")

    @field_validator("inoculated_at", "dumped_at", mode="after")
    @classmethod
    def truncate_to_minute(cls: Any, value: datetime | None) -> datetime | None:
        # 实际时刻业务粒度为分钟，写入前统一截断秒与微秒
        if value is None:
            return None
        return value.replace(second=0, microsecond=0)


FERM_YIELD_PERMISSION = "production:fermentation-yield"
EXTRACT_YIELD_PERMISSION = "production:extraction-yield"
# 发酵产量组字段：放罐产量、实际移种/放罐时刻及发酵侧台账信息，
# 整体挂发酵权限（实际时刻由罐状态「确认移种」与产量录入写入）
_FERM_FIELDS = frozenset(
    {"dump_date", "inoculated_at", "dumped_at", "yield_kg", "remark"}
)


async def _stage_permissions(
    db: AsyncSession,
    current_user: CurrentUser,
    *,
    product: str | None = None,
    write: bool = False,
) -> tuple[bool, bool]:
    """解析当前用户的工段产量权限：(发酵可见, 提炼可见)。"""
    if current_user is None:
        return (False, False)
    scope = current_page_data_scope.get()
    actor = current_page_actor.get()
    if (
        current_page_key.get() == "production:overview"
        and actor is not None
        and actor.role != "admin"
    ):
        scope_type = scope.get("scope_type") if scope else None
        has_ferm = scope_type in {"all", "production_fermentation"}
        has_extract = scope_type in {"all", "production_extraction"}
        if product is not None:
            grants = await PagePermissionService().effective_grants(db, user=actor)
            return overview_product_stages(
                grants, product, "operate" if write else "query"
            )
        return has_ferm, has_extract
    from app.platform.identity.rbac import resolve_user_permissions

    perms = await resolve_user_permissions(db, current_user.id)
    if "*" in perms:
        return (True, True)
    return (
        FERM_YIELD_PERMISSION in perms,
        EXTRACT_YIELD_PERMISSION in perms,
    )


def _filter_actual_payload(
    item: dict[str, Any], has_ferm: bool, has_extract: bool
) -> dict[str, Any]:
    """按工段权限过滤批次产量字段：无权字段不出接口。"""
    if not has_ferm:
        for key in ("yield_kg", "inoculated_at", "dumped_at", "dump_date", "remark"):
            item.pop(key, None)
    if not has_extract:
        item.pop("extract_kg", None)
    return item


class MonthCapacityBody(BaseModel):
    planned_capacity_kg: float | None = Field(
        None, ge=0, description="本月计划产能(kg)"
    )


async def _append_todo_alerts(
    db: AsyncSession,
    payload: dict[str, Any],
    *,
    product: str,
    today: date,
    archive: ScheduleExcelArchive,
) -> None:
    """看板播报里的待处理提示：换表后没补录原因的变动、日子过了没记录也没登记的进罐。

    处理完（登记原因 / 标记不用处理 / 补录进罐）自动消失；板上原本没有别的
    播报时，"运行正常"的兜底文案让位给提示。
    """
    changes = await schedule_todo_service.list_open_changes(
        db, product_code=product, today=today
    )
    missing = await schedule_todo_service.list_missing_inoculations(
        db, product_code=product, today=today, archive=archive
    )
    texts = [
        text
        for text in (
            schedule_todo_service.change_alert_text(changes),
            schedule_todo_service.missing_alert_text(missing),
        )
        if text
    ]
    if not texts:
        return
    alerts = payload.setdefault("alerts", [])
    alerts[:] = [alert for alert in alerts if alert.get("text") != board.NO_ALERT_TEXT]
    alerts.extend({"level": "warn", "text": text} for text in texts)


async def _batch_timeline_block(
    db: AsyncSession,
    *,
    product: str,
    rows: list[list[Any]],
    block: dict[str, Any],
    maintenance: list[dict[str, Any]],
    tanks: list[dict[str, Any]],
    actuals: list[dict[str, Any]],
    now: datetime,
) -> dict[str, Any]:
    """「批次实时状态」数据：一个批号一行，从种子到放罐。

    罐状态、KPI、产量录入仍走原有管线，这里只读地另算一份；产品还没有
    批次时间线（排产解析未接入）时 batch_timeline=False、batches 为空，
    前端退回按罐展示。
    """
    plan = schedule_planned_events.planned_events(product, rows)
    # 没有排产安排，或产品还没定义阶段顺序（如林可、色氨酸）：不给批次时间线
    if not plan.events or not schedule_batch_board.supports(product):
        return {"batches": [], "batch_timeline": False}
    # 异常登记多取前后两个月：在途批次可能跨扎帐周期
    span = schedule_batch_board.MAX_ACTIVE
    anomalies = await schedule_anomaly_service.list_anomalies_for_export(
        db,
        product_code=product,
        date_from=block["start"] - span,
        date_to=block["end"] + span,
    )
    return {
        "batch_timeline": True,
        "batches": schedule_batch_board.build_batch_rows(
            product_code=product,
            events=plan.events,
            actuals=actuals,
            anomalies=[item.record for item in anomalies],
            maintenance=maintenance,
            tanks=tanks,
            now=now,
        ),
    }


@router.get("/fermentation-board", summary="发酵车间实时看板（计划驱动，可按周期回看）")
async def get_fermentation_board(
    db: AsyncSession = Depends(get_db),
    date: date | None = Query(
        None, description="查看周期内任意日期（YYYY-MM-DD）；缺省为今天所在周期"
    ),
    product: str = Query("FA", description="产品代码（如 FA/MC/DR/LV/MV）"),
    current_user: CurrentUser = None,
) -> Any:
    require_overview_section(product)
    has_ferm, has_extract = await _stage_permissions(db, current_user, product=product)
    if not (has_ferm or has_extract):
        raise HTTPException(403, "无该产品工序数据权限")
    now = datetime.now(BEIJING_TZ).replace(tzinfo=None)
    ref_date = date or now.date()
    archive = await board.load_archive_covering(db, ref_date, product)
    if archive is None:
        # 无存档（如新产线排产未上传）：发酵段无数据；统一扎帐周期
        # （27日～26日）覆盖所选日期时，提炼入库合计仍按该周期返回
        period_start, period_end = board.unified_accounting_period(now.date())
        unified_covers = period_start <= ref_date <= period_end
        uncovered_payload: dict[str, Any] = {
            "covered": False,
            "period": None,
            "kpis": None,
            "tanks": [],
            "recent": [],
            "trend": None,
            "alerts": [],
            "is_current_period": unified_covers,
            "maintenance": [],
            "dumped_batches": [],
            "extraction": None,
            "extraction_ledger": [],
            "batches": [],
            "batch_timeline": False,
        }
        if unified_covers:
            uncovered_payload["period"] = {
                "start": period_start.isoformat(),
                "end": period_end.isoformat(),
                "label": (
                    f"{period_start.month}月{period_start.day}日～"
                    f"{period_end.month}月{period_end.day}日"
                ),
            }
            if has_extract:
                uncovered_payload[
                    "extract_finished_inbound_kg"
                ] = await board.get_warehouse_finished_inbound_kg(
                    db,
                    product_code=product,
                    period_start=period_start,
                    period_end=period_end,
                )
        return success_response(
            data=uncovered_payload,
            message=f"尚未上传覆盖 {ref_date.isoformat()} 所在扎帐周期的排产 Excel",
        )
    # FA / DR / MP(及他汀 LV/MV，复用 MP 管线+103自然月块解析) 排产表
    # 格式不同：块定位与看板组装按产品分派
    build_board_fn: Any
    if product == "DR":
        find_block = board.find_dr_period_block
        build_board_fn = partial(
            board.build_dr_board, default_time=await board.dr_dump_time(db)
        )
    elif product in ("MC", "LV", "MV"):
        find_block = partial(board.find_mp_period_block, product=product)
        build_board_fn = partial(board.build_mp_board, product=product)
    else:
        find_block = board.find_period_block
        build_board_fn = board.build_board
    block = find_block(archive.rows, datetime.combine(ref_date, datetime_time(12, 0)))
    if block is None:
        return success_response(
            data=None,
            message=(
                f"排产表未覆盖 {ref_date.isoformat()}，请上传对应扎帐周期的排产 Excel"
            ),
        )
    is_current = block["start"] <= now.date() <= block["end"]
    # 统一按真实当前时间计算：历史月用"现在"回看（已过放罐窗口的批次即为已放罐），
    # 不把时间假装回到周期末
    as_of = now
    maintenance: list[dict[str, Any]] = []
    if is_current:
        maintenance = [
            board.serialize_maintenance(item)
            for item in await board.list_active_maintenance(db)
        ]
    actuals = await board.list_batch_actuals(
        db,
        period_start=block["start"],
        period_end=block["end"],
        product_code=product,
    )
    actual_rows = [board.serialize_batch_actual(item) for item in actuals]
    for row in actual_rows:
        _filter_actual_payload(row, has_ferm, has_extract)
    schedule = archive.rows
    if product == "FA" and has_ferm:
        schedule = await board.fa_period_rows(db, schedule, actual_rows)
    payload = build_board_fn(
        schedule,
        maintenance,
        as_of,
        actuals=actual_rows,
        block=block,
    )
    if payload is None:
        return success_response(
            data=None,
            message="排产表未覆盖当前日期，请上传当前扎帐周期的排产 Excel",
        )
    payload["is_current_period"] = is_current
    if has_ferm:
        payload.update(
            await _batch_timeline_block(
                db,
                product=product,
                rows=schedule,
                block=block,
                maintenance=maintenance,
                tanks=payload.get("tanks") or [],
                actuals=actual_rows,
                now=as_of,
            )
        )
    else:
        payload["batches"] = []
        payload["batch_timeline"] = False
    setting = await board.get_month_setting(db, block["start"], product)
    payload["month_planned_capacity_kg"] = (
        setting.planned_capacity_kg if setting else None
    )
    # 「提炼已出成品（仓储成品入库）」：当期仓储成品入库合计（KG），
    # 跟随所选扎帐周期；仅提炼权限返回，仓储侧异常已在 service 内降级为 None
    payload["extract_finished_inbound_kg"] = (
        await board.get_warehouse_finished_inbound_kg(
            db,
            product_code=product,
            period_start=block["start"],
            period_end=block["end"],
        )
        if has_extract
        else None
    )
    # 下周期排产未上传提醒：当前周期剩余 ≤3 天且无存档覆盖下一周期
    # （内部自筛临期窗口，其余情形零额外查询；历史回看自然静音）
    schedule_alert = await board.next_period_coverage_alert(
        db, product_code=product, block=block, today=now.date()
    )
    if schedule_alert:
        payload.setdefault("alerts", []).append(schedule_alert)
    # 排产留痕三期的提示：只看当前周期（历史回看不提示），处理完自动消失
    if is_current:
        await _append_todo_alerts(
            db, payload, product=product, today=now.date(), archive=archive
        )
    # 「提炼已出成品」以成品日报为唯一数据源：合计/天数/实时收率按日报覆盖
    if has_extract:
        daily_quantities = await board.sum_extraction_daily_reports(
            db, block["start"], block["end"], product
        )
        payload["extraction"] = board.apply_daily_extract_source(
            payload.get("extraction"), daily_quantities
        )
    # 工段数据权限：发酵侧模块（KPI/罐状态/产量图表/最近完成）挂发酵权限，
    # 提炼汇总挂提炼权限，收率需双权限（有任一权限缺失时字段不出接口）
    if not has_extract:
        payload["extraction"] = None
        payload["extraction_ledger"] = None
        for item in payload.get("recent") or []:
            item.pop("extract_kg", None)
            item.pop("batch_yield_rate", None)
    if not has_ferm:
        payload["kpis"] = None
        payload["tanks"] = []
        payload["recent"] = []
        payload["trend"] = None
        payload["maintenance"] = []
        payload["month_planned_capacity_kg"] = None
        payload["alerts"] = [schedule_alert] if schedule_alert else []
        # The extraction form needs the schedule batch and its planned date.
        payload["dumped_batches"] = [
            {
                field: value
                for field, value in item.items()
                if field in {"batch_no", "dump_date", "dump_plan_at"}
            }
            for item in payload.get("dumped_batches") or []
        ]
        if has_extract:
            payload["extraction_ledger"] = [
                {
                    field: value
                    for field, value in item.items()
                    if field in {"batch_no", "dump_date", "extract_kg"}
                }
                for item in payload.get("extraction_ledger") or []
            ]
        if payload["extraction"] is not None:
            for field in (
                "ferment_total_kg",
                "ferment_batches",
                "rate_realtime",
                "rate_paired",
            ):
                payload["extraction"][field] = None
    return success_response(data=payload)


@router.get(
    "/production-summary",
    summary="生产汇总（五产线发酵/提炼关键指标）",
)
async def get_production_summary(
    db: AsyncSession = Depends(get_db),
    date: date | None = Query(
        None, description="参考日期 YYYY-MM-DD，默认今天（按扎帐周期取数）"
    ),
    current_user: CurrentUser = None,
) -> Any:
    has_ferm, has_extract = await _stage_permissions(db, current_user)
    actor = current_page_actor.get()
    product_stages = None
    if (
        actor is not None
        and actor.role != "admin"
        and current_page_key.get() == "production:overview"
    ):
        grants = await PagePermissionService().effective_grants(db, user=actor)
        product_stages = {
            code: overview_product_stages(grants, code) for code in PRODUCT_NAMES
        }
    now = datetime.now(BEIJING_TZ).replace(tzinfo=None)
    payload = await board.build_production_summary(
        db,
        ref_date=date or now.date(),
        has_ferm=has_ferm,
        has_extract=has_extract,
        product_stages=product_stages,
        # 汇总按所选月 15 日取数，漏录/进度/排产告警按真实今天门控
        today=now.date(),
        alert_now=now,
    )
    visible = overview_visible_sections()
    if visible is not None:
        payload["rows"] = [
            row for row in payload["rows"] if row["product_code"] in visible
        ]
    return success_response(data=payload)


@router.get("/tank-maintenance", summary="发酵罐检修标注列表（进行中）")
async def list_tank_maintenance(
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = None,
) -> Any:
    has_ferm, _ = await _stage_permissions(db, current_user)
    if not has_ferm:
        raise HTTPException(status_code=403, detail="无发酵数据权限")
    items = await board.list_active_maintenance(db)
    return success_response(data=[board.serialize_maintenance(item) for item in items])


@router.post("/tank-maintenance", summary="标记发酵罐检修（同罐进行中则更新）")
async def mark_tank_maintenance(
    body: MaintenanceBody,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = None,
) -> Any:
    has_ferm, _ = await _stage_permissions(db, current_user)
    if not has_ferm:
        raise HTTPException(status_code=403, detail="无发酵数据权限")
    item = await board.upsert_maintenance(
        db,
        tank_no=body.tank_no,
        reason=body.reason,
        expected_recovery_date=body.expected_recovery_date,
        created_by=current_user.id if current_user else None,
    )
    return success_response(
        data=board.serialize_maintenance(item), message="已标记检修"
    )


@router.delete("/tank-maintenance/{item_id}", summary="解除发酵罐检修标注")
async def remove_tank_maintenance(
    item_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = None,
) -> Any:
    has_ferm, _ = await _stage_permissions(db, current_user)
    if not has_ferm:
        raise HTTPException(status_code=403, detail="无发酵数据权限")
    item = await board.get_maintenance(db, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="检修标注不存在")
    await board.delete_maintenance(
        db, item, deleted_by=current_user.id if current_user else None
    )
    return success_response(data=None, message="已解除检修")


class Fa450BatchActual(BaseModel):
    batch_no: str
    discharge_tank: str
    dump_date: date | None
    inoculated_at: datetime | None
    dumped_at: datetime | None
    yield_kg: float | None


@router.get(
    "/mv/fermentation/details",
    summary="美伐他汀发酵单批排产与实绩",
)
async def get_mv_fermentation_details(
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = None,
    include_history: bool = False,
    batch_no: str | None = Query(default=None, min_length=1, max_length=64),
) -> ApiResponseEnvelope[MvFermentationDetails]:
    require_overview_section("MV")
    has_ferm, _ = await _stage_permissions(db, current_user, product="MV")
    if not has_ferm:
        raise HTTPException(403, "无美伐他汀发酵数据权限")
    data = await read_statin_fermentation_details(
        db, "MV", include_history=include_history, batch_no=batch_no
    )
    return ApiResponseEnvelope(data=data)


@router.get(
    "/lv/fermentation/details",
    summary="洛伐他汀发酵单批排产与实绩",
)
async def get_lv_fermentation_details(
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = None,
    include_history: bool = False,
    batch_no: str | None = Query(default=None, min_length=1, max_length=64),
) -> ApiResponseEnvelope[MvFermentationDetails]:
    require_overview_section("LV")
    has_ferm, _ = await _stage_permissions(db, current_user, product="LV")
    if not has_ferm:
        raise HTTPException(403, "无洛伐他汀发酵数据权限")
    data = await read_statin_fermentation_details(
        db, "LV", include_history=include_history, batch_no=batch_no
    )
    return ApiResponseEnvelope(data=data)


async def _require_statin_workbook(
    db: AsyncSession, current_user: CurrentUser, product: str, *, write: bool = False
) -> None:
    require_overview_section(product)
    has_ferm, _ = await _stage_permissions(
        db, current_user, product=product, write=write
    )
    if not has_ferm:
        raise HTTPException(403, f"无{PRODUCT_NAMES[product]}发酵数据权限")


@router.get("/mv/fermentation/source", summary="读取MV飞书实绩快照")
async def get_mv_workbook(
    version: uuid.UUID | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = None,
) -> ApiResponseEnvelope[Fa450WorkbookSnapshot]:
    await _require_statin_workbook(db, current_user, "MV")
    return ApiResponseEnvelope(data=await read_snapshot(db, version, MV_WORKBOOK))


@router.put("/mv/fermentation/source", summary="设置MV飞书原表")
async def put_mv_workbook(
    body: Fa450Connection | WorkbookSchedule | MvIntegrityUpdate | MvSourceLinkUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = None,
) -> ApiResponseEnvelope[Fa450WorkbookSnapshot]:
    await _require_statin_workbook(db, current_user, "MV", write=True)
    if isinstance(body, (MvIntegrityUpdate, MvSourceLinkUpdate)):
        return ApiResponseEnvelope(
            data=await update_mv_integrity(db, MV_WORKBOOK, body)
        )
    if isinstance(body, WorkbookSchedule):
        return ApiResponseEnvelope(
            data=await set_workbook_schedule(db, MV_WORKBOOK, body)
        )
    return ApiResponseEnvelope(data=await save_connection(db, body, MV_WORKBOOK))


@router.post("/mv/fermentation/source/sync", summary="同步MV飞书实绩")
async def sync_mv_workbook(
    body: Fa450Connection | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = None,
) -> ApiResponseEnvelope[Fa450WorkbookSnapshot]:
    await _require_statin_workbook(db, current_user, "MV", write=True)
    if body is not None:
        return ApiResponseEnvelope(
            data=await save_connection(db, body, MV_WORKBOOK, sync=True)
        )
    return ApiResponseEnvelope(data=await sync_workbook(db, MV_WORKBOOK))


@router.get("/lv/fermentation/source", summary="读取LV飞书实绩快照")
async def get_lv_workbook(
    version: uuid.UUID | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = None,
) -> ApiResponseEnvelope[Fa450WorkbookSnapshot]:
    await _require_statin_workbook(db, current_user, "LV")
    return ApiResponseEnvelope(data=await read_snapshot(db, version, LV_WORKBOOK))


@router.post("/lv/fermentation/source/sync", summary="同步LV飞书实绩")
async def sync_lv_workbook(
    body: Fa450Connection | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = None,
) -> ApiResponseEnvelope[Fa450WorkbookSnapshot]:
    await _require_statin_workbook(db, current_user, "LV", write=True)
    data = (
        await save_connection(db, body, LV_WORKBOOK, sync=True)
        if body is not None
        else await sync_workbook(db, LV_WORKBOOK)
    )
    return ApiResponseEnvelope(data=data)


@router.get("/fa/450-fermentation/actuals", summary="103车间苯丙氨酸450吨发酵实绩")
async def list_fa_450_batch_actuals(
    db: AsyncSession = Depends(get_db),
) -> ApiResponseEnvelope[list[Fa450BatchActual]]:
    archive = await board.load_latest_archive(db, "FA")
    actuals = await board.list_batch_actuals(db, product_code="FA")
    tanks = board.collect_dump_tanks(archive.rows, "FA", actuals) if archive else {}
    return ApiResponseEnvelope(
        data=[
            Fa450BatchActual(
                batch_no=item.batch_no,
                discharge_tank=tanks[item.batch_no],
                dump_date=item.dump_date,
                inoculated_at=item.inoculated_at,
                dumped_at=item.dumped_at,
                yield_kg=item.yield_kg,
            )
            for item in actuals
            if tanks.get(item.batch_no) in {"302A", "303A", "304A"}
            and (
                item.dump_date
                or item.inoculated_at
                or item.dumped_at
                or item.yield_kg is not None
            )
        ],
    )


@router.get(
    "/fermentation-batch-actuals",
    summary="发酵批次实际产量列表（可按周期过滤）",
)
async def list_fermentation_batch_actuals(
    db: AsyncSession = Depends(get_db),
    period_start: date | None = Query(None, description="周期起始日（含）"),
    period_end: date | None = Query(None, description="周期结束日（含）"),
    product: str = Query("FA", description="产品代码（如 FA/MC/DR/LV/MV）"),
    current_user: CurrentUser = None,
) -> Any:
    require_overview_section(product)
    has_ferm, has_extract = await _stage_permissions(db, current_user, product=product)
    if not (has_ferm or has_extract):
        raise HTTPException(403, "无该产品工序数据权限")
    items = await board.list_batch_actuals(
        db,
        period_start=period_start,
        period_end=period_end,
        product_code=product,
    )
    archive = await board.load_latest_archive(db, product)
    tank_map = board.collect_dump_tanks(archive.rows, product, items) if archive else {}
    data = [
        _filter_actual_payload(
            {
                **board.serialize_batch_actual(item),
                "tank_no": (tank_map.get(item.batch_no) if has_ferm else None) or None,
            },
            has_ferm,
            has_extract,
        )
        for item in items
    ]
    return success_response(data=data)


@router.post(
    "/fermentation-batch-actuals", summary="录入发酵批次实际产量（同批次则更新）"
)
async def upsert_fermentation_batch_actual(
    body: BatchActualBody,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = None,
    product: str = Query("FA", description="产品代码（如 FA/MC/DR/LV/MV）"),
) -> Any:
    require_overview_section(product)
    # 字段级工段权限：发酵字段组挂发酵权限，提炼成品挂提炼权限；
    # 仅请求中显式给出的字段参与更新，防止跨工段覆盖对方已录数据
    has_ferm, has_extract = await _stage_permissions(
        db, current_user, product=product, write=True
    )
    provided = set(body.model_fields_set) - {
        "batch_no",
        "product_code",
        "expected_version",
    }
    if provided & _FERM_FIELDS and not has_ferm:
        raise HTTPException(
            status_code=403, detail="无发酵产量权限，不能修改放罐产量信息"
        )
    if "extract_kg" in provided and not has_extract:
        raise HTTPException(
            status_code=403, detail="无提炼产量权限，不能修改提炼成品产量"
        )
    if not provided & (_FERM_FIELDS | {"extract_kg"}):
        raise HTTPException(status_code=400, detail="没有可保存的产量字段")
    if not board.matches_statin_product(product, body.batch_no.strip()):
        raise HTTPException(400, "批号格式或产品前缀与当前产品不符")
    # 倒罐复合批防呆：他汀倒罐对现场只从大罐称一次总量，必须按复合批号
    # 录一条；单批号提交直接拒绝并给出正确批号（判定在服务函数内，
    # 非他汀产品/直放批/复合批号均放行）
    archive = await board.load_latest_archive(db, product)
    if archive:
        required = board.composite_batch_no_required(
            archive.rows, product, body.batch_no.strip()
        )
        if required:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"{body.batch_no.strip()} 属于倒罐复合批，"
                    f"请按复合批号 {required} 录入一条总量"
                ),
            )
    item = await board.upsert_batch_actual(
        db,
        batch_no=body.batch_no.strip(),
        dump_date=body.dump_date,
        inoculated_at=body.inoculated_at,
        dumped_at=body.dumped_at,
        yield_kg=body.yield_kg,
        extract_kg=body.extract_kg,
        remark=body.remark,
        product_code=product,
        created_by=current_user.id if current_user else None,
        provided_fields=provided,
        expected_version=body.expected_version,
    )
    return success_response(
        data=_filter_actual_payload(
            board.serialize_batch_actual(item), has_ferm, has_extract
        ),
        message="已保存批次产量",
    )


@router.delete("/fermentation-batch-actuals/{item_id}", summary="删除发酵批次实际产量")
async def remove_fermentation_batch_actual(
    item_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = None,
) -> Any:
    has_ferm, has_extract = await _stage_permissions(db, current_user)
    if not (has_ferm and has_extract):
        raise HTTPException(
            status_code=403, detail="删除完整批次产量需全部生产数据权限"
        )
    item = await board.get_batch_actual(db, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="批次产量记录不存在")
    require_overview_section(item.product_code)
    if not all(
        await _stage_permissions(
            db, current_user, product=item.product_code, write=True
        )
    ):
        raise HTTPException(403, "删除批次产量需要该产品两道工序的操作权限")
    await board.delete_batch_actual(
        db, item, deleted_by=current_user.id if current_user else None
    )
    return success_response(data=None, message="已删除批次产量记录")


@router.post("/fermentation-month-capacity", summary="设置当前扎帐月计划产能(kg)")
async def set_fermentation_month_capacity(
    body: MonthCapacityBody,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = None,
    product: str = Query("FA", description="产品代码（如 FA/MC/DR/LV/MV）"),
) -> Any:
    require_overview_section(product)
    has_ferm, _ = await _stage_permissions(
        db, current_user, product=product, write=True
    )
    if not has_ferm:
        raise HTTPException(status_code=403, detail="无发酵数据权限")
    archive = await board.load_latest_archive(db, product)
    if archive is None:
        raise HTTPException(
            status_code=400, detail="尚未上传排产 Excel，无法确定当前周期"
        )
    period = board.current_period(
        archive.rows,
        datetime.now(BEIJING_TZ).replace(tzinfo=None),
        product,
    )
    if period is None:
        raise HTTPException(
            status_code=400, detail="排产表未覆盖当前日期，无法确定当前周期"
        )
    item = await board.upsert_month_setting(
        db,
        period_start=period[0],
        period_end=period[1],
        planned_capacity_kg=body.planned_capacity_kg,
        product_code=product,
        updated_by=current_user.id if current_user else None,
    )
    return success_response(
        data=board.serialize_month_setting(item), message="已保存本月计划产能"
    )


@router.get(
    "/production-line-status",
    summary="产品生产线停产状态（停产品线代码 + 各自最近一次事件）",
)
async def list_production_line_status(
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = None,
) -> Any:
    halted_map = await board.get_line_halted_map(db)
    halted_codes = sorted(code for code, halted in halted_map.items() if halted)
    visible = overview_visible_sections()
    if visible is not None:
        halted_codes = [code for code in halted_codes if code in visible]
    latest = await board.latest_line_halt_events(db, halted_codes)
    return success_response(
        data={
            "halted": halted_codes,
            "latest_events": {
                code: board.serialize_line_halt_event(item)
                for code, item in latest.items()
            },
        }
    )


@router.get(
    "/production-line-status/events",
    summary="产品生产线停产/复产事件时间线（新→旧）",
)
async def list_production_line_halt_events(
    product: str | None = Query(None, description="按产品代码过滤"),
    limit: int = Query(100, ge=1, le=500, description="返回条数"),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = None,
) -> Any:
    visible = overview_visible_sections()
    if visible is not None:
        if product is None:
            raise HTTPException(403, "生产管理概览中需指定可见产品")
        require_overview_section(product)
    if product is not None and product not in board.PRODUCTION_LINE_CODES:
        raise HTTPException(status_code=400, detail=f"未知的产品代码：{product}")
    items = await board.list_line_halt_events(db, product_code=product, limit=limit)
    return success_response(
        data={"events": [board.serialize_line_halt_event(i) for i in items]}
    )


@router.post(
    "/production-line-status",
    summary="设置产品生产线停产状态（停产/恢复生产）",
)
async def set_production_line_status(
    body: ProductionLineStatusBody,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = None,
    product: str = Query(..., description="产品代码（FA/MC/LN/DR/LV/MV/TY/FL）"),
) -> Any:
    require_overview_section(product)
    if product not in board.PRODUCTION_LINE_CODES:
        raise HTTPException(status_code=400, detail=f"未知的产品代码：{product}")
    item = await board.set_line_halted(
        db,
        product_code=product,
        halted=body.halted,
        updated_by=current_user.id if current_user else None,
        reason=body.reason,
        operator_name=getattr(current_user, "name", None),
    )
    await record_audit_log(
        db,
        action="production_line_status_set",
        user_id=current_user.id if current_user else None,
        resource_type="production_line_status",
        resource_id=item.id,
        new_value={
            "product_code": product,
            "halted": body.halted,
            "reason": (body.reason or "").strip() or None,
        },
    )
    return success_response(
        data={"product_code": product, "halted": bool(item.halted)},
        message="已标记为停产中" if body.halted else "已恢复生产",
    )
