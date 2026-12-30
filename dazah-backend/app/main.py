# ruff: noqa: E402, I001
import asyncio
import gc
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from redis.exceptions import OutOfMemoryError as RedisMemoryError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.exc import TimeoutError as DatabaseTimeoutError
from starlette.exceptions import HTTPException as StarletteHTTPException

import app.modules.agent.models as _agent_models  # noqa: F401
import app.platform.audit.models as _audit_models  # noqa: F401

# Ensure platform models are registered in SQLAlchemy metadata
import app.platform.identity.models as _identity_models  # noqa: F401
from app.api.router import register_api_routes
from app.core import feishu_worker
from app.core.config import get_settings
from app.core.maintenance_middleware import MaintenanceMiddleware
from app.core.exceptions import AppException
from app.core.llm import (
    LLMConfigError,
    LLMOutputError,
    LLMProviderError,
    LLMRateLimitError,
)
from app.core.response import error_response
from app.modules.equipment.public_api import workshop_scope_options
from app.platform.audit import AuditMiddleware
from app.platform.identity.page_permissions import register_workshop_scope_options
from app.platform.identity.page_policy import (
    collect_http_route_catalog,
    register_api_catalog_provider,
)

settings = get_settings()

__all__ = ["app"]

logging.basicConfig(
    level=logging.DEBUG if settings.DEBUG else logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)

# 抑制第三方库的 DEBUG 日志噪音
logging.getLogger("sqlalchemy").setLevel(logging.WARNING)
logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logging.getLogger("websockets").setLevel(logging.WARNING)

logger = logging.getLogger(__name__)

# Register only the identity-aware Agent tool providers.
from app.modules.agent.tool_registration import ensure_agent_tools_registered  # noqa: E402

ensure_agent_tools_registered()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    logger.info("Starting %s (%s)", settings.APP_NAME, settings.APP_ENV)

    if settings.is_production and not getattr(app.state, "startup_heap_frozen", False):
        # Collect import-time garbage before opening sessions or starting jobs.
        # The route/model graph lives for this worker's lifetime. Avoid paging
        # it back in during full collections on the request event loop.
        gc.collect()
        gc.freeze()
        app.state.startup_heap_frozen = True

    from app.core.database import async_session_factory
    from app.core.schema_guard import assert_database_schema_current

    async with async_session_factory() as schema_db:
        await assert_database_schema_current(schema_db)

    from app.platform.identity.service import bootstrap_local_users

    await bootstrap_local_users()

    # RBAC/menu seeds are additive and idempotent. Existing module grants,
    # users and custom menus are never deleted or overwritten.
    from app.platform.identity.rbac import seed_menus, seed_permissions

    try:
        async with async_session_factory() as seed_db:
            await seed_permissions(seed_db)
    except Exception:
        logger.exception("RBAC permission seed failed (non-fatal)")
    try:
        async with async_session_factory() as seed_db:
            await seed_menus(seed_db)
    except Exception:
        logger.exception("RBAC menu seed failed (non-fatal)")

    # A replacement may preflight while the old API serves. Reconciliation,
    # long connections and job ownership must wait for the old lifespan to end.
    if settings.APP_ENV == "development":
        handover = getattr(app.state, "dev_wait_for_handover", None)
        if handover is not None:
            await handover()

    # 验证 AI 审核：重启会杀死后台审核 job，孤儿 processing 翻 failed
    from app.modules.quality.service.validation_review import (
        reconcile_orphaned_reviews,
    )

    try:
        async with async_session_factory() as session:
            await reconcile_orphaned_reviews(session)
    except Exception:
        logger.exception("Validation review orphan reconciliation failed (non-fatal)")

    from app.modules.warehouse.feishu_events import register_feishu_event_handlers

    register_feishu_event_handlers()

    from app.modules.equipment.scheduler import (
        calibration_reminder_loop,
        maintenance_plan_loop,
        stop_calibration_reminder_flag,
        stop_maintenance_plan_flag,
        stop_timeout_flag,
        timeout_scan_loop,
    )
    from app.platform.identity.scheduler import (
        member_sync_loop,
        stop_member_sync_flag,
    )

    maintenance_plan_task = asyncio.ensure_future(maintenance_plan_loop())
    timeout_task = asyncio.ensure_future(timeout_scan_loop())
    calibration_reminder_task = asyncio.ensure_future(calibration_reminder_loop())
    member_task = asyncio.ensure_future(member_sync_loop())

    hr_member_task: asyncio.Task[None] | None = None
    try:
        from app.modules.hr.contract_settings_api import hr_member_sync_loop

        hr_member_task = asyncio.create_task(hr_member_sync_loop())
    except Exception:
        logger.exception("HR member sync task could not start (non-fatal)")

    # ── 仓储模块飞书 WebSocket 长连接（模块独立应用凭据） ──
    if settings.FEISHU_WS_ISOLATED:
        feishu_worker.worker = feishu_worker.FeishuWorker()
        await feishu_worker.worker.start()
    else:
        from app.modules.warehouse.ws_client import (
            set_main_loop as set_warehouse_ws_main_loop,
        )
        from app.modules.warehouse.ws_client import (
            start_ws_from_db as start_warehouse_ws,
        )

        set_warehouse_ws_main_loop(asyncio.get_running_loop())
        await start_warehouse_ws()

    # ── 生产计划/产销计划/FL 批次月表飞书 WebSocket（记录变更秒级同步）──
    try:
        from app.modules.production.ws_client import (
            start_ws_from_db as start_production_ws,
        )

        await start_production_ws()
    except Exception:
        logger.exception("生产飞书长连接启动失败（不阻断启动）")

    # ── 设备飞书长连接，同一应用的质控群消息由生产模块处理 ──
    equipment_ws_task: asyncio.Task[None] | None = None
    if settings.EQUIPMENT_FEISHU_APP_ID and settings.EQUIPMENT_FEISHU_APP_SECRET:
        from app.modules.equipment.feishu.ws_client import start_equipment_ws

        from app.modules.production.ws_client import route_shared_photo_message

        equipment_ws_task = asyncio.create_task(
            start_equipment_ws(message_router=route_shared_photo_message)
        )

    # ── 安全模块专属飞书事件订阅（WebSocket 长连接，独立应用凭据）──
    safety_ws_task: asyncio.Task[None] | None = None
    if feishu_worker.worker is None:
        from app.modules.safety.feishu.event_client import start_ws, stop_ws

        safety_ws_task = asyncio.create_task(start_ws())

        # ── 人事模块专属飞书长连接（合同/岗位调动审批卡片回调）──
        try:
            from app.modules.hr.feishu.ws_client import start_hr_ws_if_configured

            await start_hr_ws_if_configured()
        except Exception:
            logger.exception("人事飞书长连接启动失败（不阻断启动）")

    # ── 安全模块定时任务调度引擎 ──
    from app.modules.safety.scheduler import (
        scheduled_task_loop,
        stop_scheduled_task_flag,
    )

    scheduler_task = asyncio.create_task(scheduled_task_loop())

    # ── 安全模块页面镜像独立同步循环（不依赖统一调度引擎，见 scheduled.py 注释） ──
    from app.modules.safety.scheduled import mirror_sync_loop

    safety_mirror_sync_task = asyncio.create_task(mirror_sync_loop())

    # ── 妙搭作业票镜像同步循环（每 60 秒；原作业票引擎已下线） ──
    from app.modules.safety.scheduled import miao_permit_sync_loop

    miao_permit_sync_task = asyncio.create_task(miao_permit_sync_loop())

    # ── 统一调度引擎（平台级，各模块可渐进迁移）──
    from app.platform.scheduler import (
        ScheduleConfig,
        SchedulerEngine,
        SchedulerRegistry,
        TaskDefinition,
    )

    scheduler_registry = SchedulerRegistry()
    scheduler_engine = SchedulerEngine(scheduler_registry)

    from app.platform.audit.retention import user_operation_retention_task

    scheduler_registry.register_task(user_operation_retention_task)

    from app.modules.administration.scheduled import (
        AdministrationFeishuReadSyncGenerator,
    )
    from app.modules.equipment.scheduled import (
        EquipmentHealthSnapshotGenerator,
        EquipmentMonthlyHealthReportGenerator,
        RepairLedgerMirrorSyncGenerator,
        SparePartPurchaseScanGenerator,
        InspectionFeishuMirrorFullSyncGenerator,
        InspectionFeishuMirrorSyncGenerator,
        EquipmentSyncOverrides,
        SparePartHardwareSyncGenerator,
    )
    from app.modules.energy.scheduler import EnergyCardWorker
    from app.modules.hr.scheduler import (
        ContractExpiryReminderGenerator,
        ContractSignReminderGenerator,
        MailFetchScanner,
        OffboardingReminderGenerator,
        ResumeFolderScanner,
    )
    from app.modules.production.scheduled import (
        ProductionPlanFeishuSyncGenerator,
        ProductionSyncOverrides,
        create_production_sheet_engines,
    )
    from app.modules.quality.read_mirror import register_quality_read_mirror
    from app.modules.quality.scheduled import (
        AttachmentCacheWarmupGenerator,
        ChangeActionPlanReminderGenerator,
        InspectionFinishedMirrorFullSyncGenerator,
        InspectionFinishedMirrorSyncGenerator,
        InspectionInstrumentMirrorFullSyncGenerator,
        InspectionInstrumentMirrorSyncGenerator,
        InspectionItemsMirrorFullSyncGenerator,
        InspectionItemsMirrorSyncGenerator,
        InspectionMaterialMirrorFullSyncGenerator,
        InspectionMaterialMirrorSyncGenerator,
        ItemsStockAlertPushGenerator,
        SupplierQualificationMirrorFullSyncGenerator,
        SupplierQualificationMirrorSyncGenerator,
        TrendAlertEscalationGenerator,
        TrendAlertMonthlyAnalysisGenerator,
    )
    from app.modules.registration.scheduled import CertificateReminderGenerator
    from app.modules.warehouse.scheduler import (
        WarehouseFeishuAnalysisGenerator,
        WarehouseFeishuDailySyncGenerator,
    )
    from app.modules.agent.scheduled import (
        AgentAutomationGenerator,
        AgentPushDeliveryGenerator,
        create_access_scope_sync_engine,
    )

    access_scope_sync_engine = create_access_scope_sync_engine()
    scheduler_registry.register_generator(AgentAutomationGenerator())
    scheduler_registry.register_generator(AgentPushDeliveryGenerator())
    scheduler_registry.register_generator(ProductionPlanFeishuSyncGenerator())
    scheduler_registry.register_generator(ProductionSyncOverrides())
    scheduler_registry.register_generator(EquipmentSyncOverrides())
    scheduler_registry.register_generator(InspectionFeishuMirrorSyncGenerator())
    scheduler_registry.register_generator(InspectionFeishuMirrorFullSyncGenerator())
    scheduler_registry.register_generator(RepairLedgerMirrorSyncGenerator())
    scheduler_registry.register_generator(SparePartHardwareSyncGenerator())
    scheduler_registry.register_generator(EquipmentHealthSnapshotGenerator())
    scheduler_registry.register_generator(SparePartPurchaseScanGenerator())
    scheduler_registry.register_generator(EquipmentMonthlyHealthReportGenerator())
    scheduler_registry.register_generator(WarehouseFeishuDailySyncGenerator())
    scheduler_registry.register_generator(WarehouseFeishuAnalysisGenerator())
    register_quality_read_mirror(scheduler_registry, settings, owner="api")
    scheduler_registry.register_generator(AdministrationFeishuReadSyncGenerator())
    scheduler_registry.register_generator(CertificateReminderGenerator())
    scheduler_registry.register_generator(ChangeActionPlanReminderGenerator())
    scheduler_registry.register_generator(TrendAlertEscalationGenerator())
    scheduler_registry.register_generator(TrendAlertMonthlyAnalysisGenerator())
    scheduler_registry.register_generator(AttachmentCacheWarmupGenerator())
    scheduler_registry.register_generator(SupplierQualificationMirrorSyncGenerator())
    scheduler_registry.register_generator(
        SupplierQualificationMirrorFullSyncGenerator()
    )
    scheduler_registry.register_generator(InspectionItemsMirrorSyncGenerator())
    scheduler_registry.register_generator(InspectionItemsMirrorFullSyncGenerator())
    scheduler_registry.register_generator(InspectionMaterialMirrorSyncGenerator())
    scheduler_registry.register_generator(InspectionMaterialMirrorFullSyncGenerator())
    scheduler_registry.register_generator(InspectionFinishedMirrorSyncGenerator())
    scheduler_registry.register_generator(InspectionFinishedMirrorFullSyncGenerator())
    scheduler_registry.register_generator(InspectionInstrumentMirrorSyncGenerator())
    scheduler_registry.register_generator(InspectionInstrumentMirrorFullSyncGenerator())
    scheduler_registry.register_generator(ItemsStockAlertPushGenerator())
    scheduler_registry.register_generator(OffboardingReminderGenerator())
    scheduler_registry.register_generator(ContractExpiryReminderGenerator())
    scheduler_registry.register_generator(ContractSignReminderGenerator())
    scheduler_registry.register_generator(ResumeFolderScanner())
    scheduler_registry.register_generator(MailFetchScanner())

    # ── 安全模块法规雷达（每周一 08:00） ──
    try:
        from app.modules.safety.scheduled import SafetyRegulationRadarGenerator

        scheduler_registry.register_generator(SafetyRegulationRadarGenerator())
    except Exception:
        logger.exception("注册安全模块法规雷达调度任务失败")

    # ── 安全模块隐患到期提醒（每天 08:00） ──
    try:
        from app.modules.safety.scheduled import SafetyHazardDueReminderGenerator

        scheduler_registry.register_generator(SafetyHazardDueReminderGenerator())
    except Exception:
        logger.exception("注册安全模块隐患到期提醒调度任务失败")

    # ── 安全模块消防器材有效期提醒（每天 08:20） ──
    try:
        from app.modules.safety.scheduled import SafetyFireExpiryReminderGenerator

        scheduler_registry.register_generator(SafetyFireExpiryReminderGenerator())
    except Exception:
        logger.exception("注册安全模块消防器材有效期提醒调度任务失败")

    # ── 安全模块特种作业证件到期提醒（每天 08:40） ──
    try:
        from app.modules.safety.scheduled import (
            SafetyCertificateExpiryReminderGenerator,
        )

        scheduler_registry.register_generator(
            SafetyCertificateExpiryReminderGenerator()
        )
    except Exception:
        logger.exception("注册安全模块证件到期提醒调度任务失败")

    # ── 安全模块安全承诺每日填报推送（每 15 分钟检查推送时间） ──
    try:
        from app.modules.safety.scheduled import SafetyCommitmentPushGenerator

        scheduler_registry.register_generator(SafetyCommitmentPushGenerator())
    except Exception:
        logger.exception("注册安全模块安全承诺推送调度任务失败")

    # ── 法规跟踪三阶段流水线（00:10 抓取 / 02:00 AI 分析 / 10:00 推送） ──
    try:
        from app.modules.regulatory_tracker.scheduled import (
            RegulatoryTrackerDailyAnalysisGenerator,
            RegulatoryTrackerDailyNotifyGenerator,
            RegulatoryTrackerNightlySyncGenerator,
            RegulatoryTrackerNotificationRecoveryGenerator,
        )

        scheduler_registry.register_generator(RegulatoryTrackerNightlySyncGenerator())
        scheduler_registry.register_generator(RegulatoryTrackerDailyAnalysisGenerator())
        scheduler_registry.register_generator(RegulatoryTrackerDailyNotifyGenerator())
        scheduler_registry.register_generator(
            RegulatoryTrackerNotificationRecoveryGenerator()
        )
    except Exception:
        logger.exception(
            "Regulatory tracker scheduled generators could not register (non-fatal)"
        )

    try:
        from app.modules.warehouse.scheduled import (
            liquid_weigh_poll_task,
            warehouse_full_sync_task,
            warehouse_sync_task,
        )

        scheduler_registry.register_task(warehouse_sync_task)
        scheduler_registry.register_task(warehouse_full_sync_task)
        scheduler_registry.register_task(liquid_weigh_poll_task)
    except Exception:
        logger.exception("Warehouse scheduled sync could not register (non-fatal)")

    try:
        from app.modules.procurement.contract_ledger_schedule import (
            contract_ledger_daily_sync_task,
        )

        scheduler_registry.register_task(contract_ledger_daily_sync_task)
    except Exception:
        logger.exception("采购合同台账每日镜像同步未能注册")

    try:
        from app.modules.environment.hazard_ledger import hazard_snapshot_task
        from app.modules.environment.inspection_ledger import inspection_snapshot_task
        from app.modules.environment.inspection_notify import (
            inspection_notification_task,
        )
        from app.modules.environment.monitoring_notify import (
            environment_notification_task,
        )
        from app.modules.environment.monitoring_sync import (
            environment_daily_sync_task,
            environment_hourly_sync_task,
            environment_realtime_sync_task,
        )

        scheduler_registry.register_task(environment_realtime_sync_task)
        scheduler_registry.register_task(environment_hourly_sync_task)
        scheduler_registry.register_task(environment_daily_sync_task)
        scheduler_registry.register_task(environment_notification_task)
        scheduler_registry.register_task(inspection_notification_task)
        scheduler_registry.register_task(hazard_snapshot_task)
        scheduler_registry.register_task(inspection_snapshot_task)
    except Exception:
        logger.exception("环保监测定时同步未能注册")

    from app.modules.production.feishu_sync_events import (
        ProductionFeishuEventSyncGenerator,
        prune_completed_feishu_events,
    )

    from app.modules.production.yield_cards import run_yield_cards

    # 群填报按分钟触发，避免与耗时的表格同步互相阻塞。
    yield_registry = SchedulerRegistry()
    yield_registry.register_task(
        TaskDefinition(
            name="production.yield_cards",
            schedule=ScheduleConfig(interval_seconds=60),
            coro=run_yield_cards,
            timeout_seconds=55,
        )
    )
    production_event_registry = SchedulerRegistry()
    production_event_registry.register_generator(ProductionFeishuEventSyncGenerator())
    production_event_registry.register_task(
        TaskDefinition(
            name="production.feishu_event_receipt_retention",
            schedule=ScheduleConfig(interval_seconds=3600),
            coro=prune_completed_feishu_events,
            timeout_seconds=30,
        )
    )
    scheduler_engines = {
        "main": scheduler_engine,
        "access_scope": access_scope_sync_engine,
        "production_events": SchedulerEngine(production_event_registry),
        "production_yield": SchedulerEngine(yield_registry),
        **create_production_sheet_engines(),
    }

    if settings.APP_ENV == "development":
        history = getattr(app.state, "dev_schedule_history", {})
        for name, engine in scheduler_engines.items():
            engine.restore_run_history(history.get(name, {}))

    scheduler_engine_tasks = [
        asyncio.create_task(engine.run(), name=f"scheduler:{name}")
        for name, engine in scheduler_engines.items()
    ]
    energy_cards = EnergyCardWorker()
    energy_cards_task = asyncio.create_task(
        energy_cards.run(), name="energy:entry-cards"
    )

    async def drain_scheduler_engines() -> dict[str, dict[str, datetime]]:
        energy_cards.stop()
        for engine in scheduler_engines.values():
            engine.stop()
        outcomes = await asyncio.gather(
            *(
                asyncio.wait_for(task, timeout=10)
                for task in [*scheduler_engine_tasks, energy_cards_task]
            ),
            return_exceptions=True,
        )
        for outcome in outcomes:
            if isinstance(outcome, BaseException) and not isinstance(
                outcome, (TimeoutError, asyncio.CancelledError)
            ):
                raise outcome
        return {
            name: engine.get_run_history() for name, engine in scheduler_engines.items()
        }

    if settings.APP_ENV == "development":
        app.state.dev_drain_schedulers = drain_scheduler_engines

    from app.modules.hr.offboarding_delivery import offboarding_delivery_loop

    offboarding_delivery_task = asyncio.create_task(offboarding_delivery_loop())
    logger.info("Background tasks started")
    try:
        yield
    finally:
        offboarding_delivery_task.cancel()
        await asyncio.gather(offboarding_delivery_task, return_exceptions=True)

    stop_maintenance_plan_flag.set()
    stop_timeout_flag.set()
    stop_calibration_reminder_flag.set()
    stop_member_sync_flag.set()

    # 停止安全模块 WebSocket
    if safety_ws_task is not None:
        await stop_ws()
        safety_ws_task.cancel()

    # 停止定时任务调度引擎
    stop_scheduled_task_flag.set()
    scheduler_task.cancel()

    # ── 停止页面镜像独立同步循环 ──
    from app.modules.safety.scheduled import _mirror_sync_stop

    _mirror_sync_stop.set()
    safety_mirror_sync_task.cancel()
    miao_permit_sync_task.cancel()

    from app.modules.production.ws_client import stop_ws as stop_production_ws

    # ── 停止统一调度引擎 ──
    try:
        await drain_scheduler_engines()
    finally:
        # 产量推送任务会按应用建立监听，调度停止后再关闭生产长连接。
        await stop_production_ws()

    # 停止设备模块 WebSocket
    if equipment_ws_task:
        from app.modules.equipment.feishu.ws_client import stop_equipment_ws

        await stop_equipment_ws()
        equipment_ws_task.cancel()
        await asyncio.gather(equipment_ws_task, return_exceptions=True)

    if feishu_worker.worker is None:
        from app.modules.warehouse.ws_client import stop_ws as stop_warehouse_ws

        await stop_warehouse_ws()

        # 停止人事模块飞书长连接
        try:
            from app.modules.hr.feishu.ws_client import stop_hr_ws

            stop_hr_ws()
        except Exception:
            logger.exception("人事飞书长连接停止失败")

    maintenance_plan_task.cancel()
    timeout_task.cancel()
    calibration_reminder_task.cancel()
    member_task.cancel()
    if hr_member_task is not None:
        hr_member_task.cancel()

    logger.info("Shutting down %s", settings.APP_NAME)


@asynccontextmanager
async def managed_lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    try:
        from app.modules.energy.report_runtime import ReportRuntime

        async with lifespan(app):
            reports = ReportRuntime()
            app.state.energy_reports = reports
            try:
                yield
            finally:
                await reports.close()
                del app.state.energy_reports
    finally:
        if feishu_worker.worker is not None:
            try:
                await feishu_worker.worker.close()
            finally:
                feishu_worker.worker = None


app = FastAPI(
    title=settings.APP_NAME,
    description="原料药事业部工厂基座系统",
    version="0.1.0",
    lifespan=managed_lifespan,
    docs_url="/docs" if not settings.is_production else None,
    redoc_url="/redoc" if not settings.is_production else None,
    openapi_url=None if settings.is_production else "/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.browser_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Enforce the same RBAC decision used by the permission simulator. Module
# access defaults to explicit grants; ``MODULE_ACCESS_MODE=all`` is retained
# only as a development compatibility override and is ignored in production.
from app.platform.identity.permission_middleware import PermissionMiddleware  # noqa: E402

app.add_middleware(MaintenanceMiddleware)
app.add_middleware(PermissionMiddleware)
app.add_middleware(AuditMiddleware)
# Admission precedes identity DB access; the inner instance journals only after
# identity authentication has supplied the authoritative owner.
app.add_middleware(
    MaintenanceMiddleware,
    journal=False,
    bulk_reads=frozenset(
        f"{settings.API_V1_PREFIX}/energy/reporting/{path}"
        for path in ("workbook", "workbook/export", "workbook/history", "datasets")
    ),
)

register_api_routes(app.router, base_prefix=settings.API_V1_PREFIX)


@app.exception_handler(AppException)
async def app_exception_handler(request: Request, exc: AppException) -> JSONResponse:
    return error_response(
        message=exc.message,
        detail=exc.detail_msg,
        status_code=exc.status_code,
    )


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(
    request: Request, exc: StarletteHTTPException
) -> JSONResponse:
    return error_response(
        message=str(exc.detail),
        status_code=exc.status_code,
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    errors = exc.errors()
    detail = "; ".join(f"{e.get('loc', [''])[-1]}: {e.get('msg', '')}" for e in errors)
    return error_response(
        message="请求参数校验失败",
        detail=detail,
        status_code=422,
    )


@app.exception_handler(IntegrityError)
async def database_integrity_exception_handler(
    request: Request, _exc: IntegrityError
) -> JSONResponse:
    logger.warning(
        "database integrity conflict: %s %s",
        request.method,
        request.url.path,
    )
    return error_response(
        message="数据状态冲突，请刷新后重试",
        status_code=409,
    )


@app.exception_handler(DatabaseTimeoutError)
@app.exception_handler(RedisMemoryError)
async def database_capacity_exception_handler(
    request: Request, _exc: DatabaseTimeoutError | RedisMemoryError
) -> JSONResponse:
    logger.warning(
        "storage capacity exhausted: %s %s", request.method, request.url.path
    )
    response = error_response(message="服务繁忙，请稍后重试", status_code=503)
    response.headers["Retry-After"] = "5"
    return response


def _llm_error_response(message: str, status_code: int) -> JSONResponse:
    return error_response(message=message, status_code=status_code)


@app.exception_handler(LLMConfigError)
async def llm_config_exception_handler(
    request: Request, exc: LLMConfigError
) -> JSONResponse:
    logger.warning(
        "LLM configuration unavailable for %s %s", request.method, request.url.path
    )
    return _llm_error_response("AI 服务尚未配置", 503)


@app.exception_handler(LLMRateLimitError)
async def llm_rate_limit_exception_handler(
    request: Request, exc: LLMRateLimitError
) -> JSONResponse:
    logger.warning("LLM rate limited for %s %s", request.method, request.url.path)
    return _llm_error_response("AI 服务繁忙，请稍后重试", 429)


@app.exception_handler(LLMOutputError)
async def llm_output_exception_handler(
    request: Request, exc: LLMOutputError
) -> JSONResponse:
    logger.warning(
        "LLM output validation failed for %s %s", request.method, request.url.path
    )
    return _llm_error_response("AI 返回结果无法校验，请稍后重试", 502)


@app.exception_handler(LLMProviderError)
async def llm_provider_exception_handler(
    request: Request, exc: LLMProviderError
) -> JSONResponse:
    logger.warning("LLM provider failed for %s %s", request.method, request.url.path)
    status_code = exc.status_code if exc.status_code in {429, 502, 503, 504} else 502
    return _llm_error_response("AI 服务调用失败，请稍后重试", status_code)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/", include_in_schema=False)
async def root() -> RedirectResponse:
    return RedirectResponse(url=settings.FRONTEND_URL)


def _page_permission_api_catalog() -> list[tuple[str, str]]:
    return collect_http_route_catalog(app.routes)


register_api_catalog_provider(_page_permission_api_catalog)
register_workshop_scope_options(workshop_scope_options)
