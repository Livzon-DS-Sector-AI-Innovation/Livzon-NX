"""Read existing production sync evidence in the authorized business page scope."""

from fastapi import Depends
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.exceptions import AppException, ForbiddenException
from app.modules.production import fa450_feishu as book
from app.modules.production.ipc_photo_config import read_ipc_photo_feishu_config
from app.modules.production.lv_workbook import LV_WORKBOOK
from app.modules.production.mv_workbook import MV_WORKBOOK
from app.modules.production.overview_visibility import PRODUCT_NAMES
from app.modules.production.production_feishu_models import (
    ProductionFeishuConfig as Config,
)
from app.modules.production.production_feishu_models import (
    ProductionFeishuSyncEvent as Event,
)
from app.modules.production.production_stage_access import overview_product_stages
from app.modules.production.schedule_excel_models import ScheduleExcelArchive as Archive
from app.modules.production.schedule_feishu_sync import PRODUCT_CODES
from app.modules.production.sync_keys import config_key, origin
from app.modules.production.workbook_runs import recent_runs
from app.platform.identity.data_scope import (
    current_page_actor,
    current_page_key,
    current_page_visible_sections,
)
from app.platform.identity.page_permissions import PagePermissionService
from app.shared import sync_control as control
from app.shared.feishu_sync_status import (
    FeishuSyncSource,
    SyncChange,
    SyncObservation,
    sync_issue,
)
from app.shared.module_api import create_module_router
from app.shared.module_registry import MODULES_BY_CODE
from app.shared.schemas import ApiResponseEnvelope

router = create_module_router(MODULES_BY_CODE["production"])
# One row per connection. Sub-tables sharing the same workbook are not new sources.
_CONNECTIONS = {
    "production:plan:sales-plan": [
        ("产销计划", "plan", "生产计划", "production_plan"),
        ("产销计划", "sales", "销售计划", "sales_plan"),
    ],
    "production:batches:workshop-101-1": [
        ("菌种培养", code, PRODUCT_NAMES[code], "seed_culture") for code in ("DR", "LN")
    ],
    "production:batches:workshop-201-2": [
        ("车间台账", "MC", PRODUCT_NAMES["MC"], "production_plan")
    ],
    "production:batches:workshop-201-3": [
        ("车间台账", "DR", PRODUCT_NAMES["DR"], "dr_ledger")
    ],
    "production:batches:workshop-203": [
        ("车间台账", "FA", PRODUCT_NAMES["FA"], "production_plan")
    ],
    "production:plan:scheduling": [
        ("排产计划", code, name, "schedule_excel")
        for code, name in PRODUCT_NAMES.items()
        if code in PRODUCT_CODES
    ],
    "production:overview": [("批次看板", "FL", PRODUCT_NAMES["FL"], "fl_batch")],
}


async def _workbook(
    db: AsyncSession, code: str, layout: book.FermentationWorkbookLayout
) -> FeishuSyncSource:
    source = FeishuSyncSource(
        category="发酵实绩",
        code=code,
        name=PRODUCT_NAMES[code],
        cadence="手动",
        minutes=10,
        state="missing",
    )
    stored = await book._setting(db, layout.setting_key)
    if stored is None:
        return source
    try:
        config = book._Connection.model_validate_json(stored.value)
    except ValidationError:
        source.state = "partial"
        source.issue = "原表配置不可用，请重新核对"
        return source
    source.state = "configured"
    if layout.managed_sync and config.auto_sync:
        source.cadence = "每 10 分钟"
        source.automatic = True
    resource = await book._resource(db, stored.id, config, layout.setting_key)
    if not resource:
        return source
    for run in await recent_runs(db, resource.id):
        failed = run.outcome == "failed"
        source.records.append(
            SyncObservation(
                label="自动同步" if run.trigger == "scheduled" else "手动同步",
                at=run.completed_at,
                rows=None if failed else run.row_count,
                result="success" if run.outcome == "updated" else run.outcome,
                issue=sync_issue(run.error) if failed else None,
            )
        )
    if not source.records and resource.last_complete_sync_at:
        source.records.append(
            SyncObservation(
                label="原表快照", at=resource.last_complete_sync_at, result="archived"
            )
        )
    if source.records:
        latest = source.records[0]
        source.state = "success" if latest.result == "unchanged" else latest.result
        source.issue = latest.issue
    return source


async def _connection(
    db: AsyncSession, category: str, code: str, name: str, target: str
) -> FeishuSyncSource:
    seed = target == "seed_culture"
    source = FeishuSyncSource(
        category=category,
        code=code,
        name=name,
        cadence="变更触发" if seed and code == "LN" else "每 10 分钟",
        state="missing",
    )
    names = [name, code] if target == "schedule_excel" else [name]
    config = (
        await db.execute(
            select(Config.id, Config.is_active, Config.updated_at)
            .where(
                Config.is_deleted.is_(False),
                Config.product_name.in_(names),
                Config.sync_target == target,
            )
            .order_by(Config.is_active.desc(), Config.updated_at.desc())
            .limit(1)
        )
    ).first()
    if not config:
        return source
    if not config.is_active:
        source.state = "disabled"
        return source
    source.state = "configured"
    source.automatic = True
    source.event_only = seed and code == "LN"
    source.minutes = None if source.event_only else 10
    if target == "schedule_excel":
        archives = await db.execute(
            select(Archive.created_at, Archive.row_count)
            .where(
                Archive.is_deleted.is_(False),
                Archive.product_code == code,
                Archive.original_path.startswith(
                    "schedule_excel/feishu-", autoescape=True
                ),
                Archive.created_at >= config.updated_at,
            )
            .order_by(Archive.created_at.desc())
            .limit(30)
        )
        source.records = [
            SyncObservation(label="排产快照", at=at, result="archived", rows=count)
            for at, count in archives
        ]
    else:
        # Several change notifications can be completed by one sync.
        times = await db.scalars(
            select(Event.completed_at)
            .distinct()
            .where(
                Event.config_id == config.id,
                Event.completed_at >= config.updated_at,
                Event.last_error.is_(None),
            )
            .order_by(Event.completed_at.desc())
            .limit(30)
        )
        source.records = [
            SyncObservation(label="变更同步", at=at, result="success") for at in times
        ]
    if source.records:
        source.state = "archived" if target == "schedule_excel" else "success"
    return source


async def production_sources(db: AsyncSession) -> list[FeishuSyncSource]:
    page = current_page_key.get()
    allowed = current_page_visible_sections.get()
    if page == "production:batches:workshop-103:ws103-phenylalanine":
        return [await _workbook(db, "FA", book.fa450_layout())]
    if page == "production:shift-log:shift-log-quality":
        if allowed == []:
            return []
        bot = await read_ipc_photo_feishu_config(db)
        return [
            FeishuSyncSource(
                category="中间体质控",
                code="ipc",
                name="群照片归档",
                cadence="群消息触发",
                automatic=True,
                event_only=True,
                state="configured"
                if bot.app_id and bot.app_secret and bot.chat_id
                else "missing",
            )
        ]
    if page not in _CONNECTIONS:
        raise ForbiddenException("未授权的同步来源")
    sources = [
        await _connection(db, *spec)
        for spec in _CONNECTIONS[page]
        if allowed is None or spec[1] in allowed
    ]
    if page == "production:overview":
        actor = current_page_actor.get()
        if actor is None:
            raise ForbiddenException("缺少当前用户")
        grants = (
            None
            if actor.role == "admin"
            else await PagePermissionService().effective_grants(db, user=actor)
        )
        for code, layout in (("MV", MV_WORKBOOK), ("LV", LV_WORKBOOK)):
            if allowed is not None and code not in allowed:
                continue
            if grants is None or overview_product_stages(grants, code)[0]:
                sources.append(await _workbook(db, code, layout))
    return sources


@router.get("/feishu/sync-overview", summary="当前生产业务可见的飞书同步概况")
async def sync_overview(
    db: AsyncSession = Depends(get_db),
) -> ApiResponseEnvelope[list[FeishuSyncSource]]:
    sources = await production_sources(db)
    await control.enrich(db, {source_key(s.code): s for s in sources})
    return ApiResponseEnvelope(data=sources)


def source_key(code: str) -> str:
    page = current_page_key.get() or ""
    if page == "production:shift-log:shift-log-quality":
        return origin("ipc", "ipc")
    for _, candidate, name, target in _CONNECTIONS.get(page, []):
        if candidate == code:
            return config_key(name, target)
    return origin("book", code)


async def _authorized(
    db: AsyncSession, code: str, *, scheduling: bool = False
) -> tuple[str, FeishuSyncSource]:
    if (current_page_key.get() == "production:plan:scheduling") != scheduling:
        raise ForbiddenException("请在对应业务页面操作")
    rows = await production_sources(db)
    row = next((r for r in rows if r.code == code), None)
    if row is None:
        raise ForbiddenException("无该数据源操作权限")
    actor = current_page_actor.get()
    if (
        current_page_key.get() == "production:overview"
        and code in ("LV", "MV")
        and actor
        and actor.role != "admin"
    ):
        grants = await PagePermissionService().effective_grants(db, user=actor)
        if not overview_product_stages(grants, code, "operate")[0]:
            raise ForbiddenException("无该产品发酵操作权限")
    return source_key(row.code), row


async def _update(
    db: AsyncSession, code: str, body: SyncChange, *, scheduling: bool = False
) -> ApiResponseEnvelope[bool]:
    key, row = await _authorized(db, code, scheduling=scheduling)
    if row.state == "partial" or (
        key.startswith("production:book:") and not row.records
    ):
        raise AppException(409, "请先完成一次原表同步")
    await control.change(db, key, row, body)
    return ApiResponseEnvelope(data=True)


@router.put("/feishu/sync-overview/{code}/policy", summary="设置生产数据源同步方式")
async def update_policy(
    code: str, body: SyncChange, db: AsyncSession = Depends(get_db)
) -> ApiResponseEnvelope[bool]:
    return await _update(db, code, body)


async def pause_schedule_for_upload(db: AsyncSession, code: str) -> None:
    """与排产存档共用事务，避免已经开始的飞书同步在上传后写回。"""
    key, row = await _authorized(db, code, scheduling=True)
    if not await control.try_lock_source(db, key):
        raise AppException(409, "该产品的飞书排产正在同步，请稍后重新上传")
    if row.state in ("missing", "disabled"):
        raise AppException(409, "飞书排产配置已变更，请重新选择文件上传")
    if await control.allowed_event(db, key):
        await control.change(db, key, row, SyncChange(enabled=False))


@router.put("/feishu/schedule/{code}/policy", summary="设置可见排产表同步方式")
async def update_schedule_policy(
    code: str, body: SyncChange, db: AsyncSession = Depends(get_db)
) -> ApiResponseEnvelope[bool]:
    return await _update(db, code, body, scheduling=True)


@router.post("/feishu/sync-overview/{code}/run", summary="立即同步当前生产业务数据源")
async def run_now(
    code: str, db: AsyncSession = Depends(get_db)
) -> ApiResponseEnvelope[bool]:
    key, row = await _authorized(db, code)
    await _manual(db, key, row)
    return ApiResponseEnvelope(data=True)


@router.post("/feishu/schedule/{code}/run", summary="立即同步可见排产表")
async def run_schedule_now(
    code: str, db: AsyncSession = Depends(get_db)
) -> ApiResponseEnvelope[bool]:
    key, row = await _authorized(db, code, scheduling=True)
    detail = await _manual(db, key, row)
    return ApiResponseEnvelope(data=True, message=detail or "排产同步完成")


async def _manual(db: AsyncSession, key: str, row: FeishuSyncSource) -> str | None:
    if row.code == "ipc" or row.state in ("disabled", "missing"):
        raise AppException(409, "此来源暂不可手动同步")
    try:
        return await execute_source(db, key, control.MANUAL)
    except AppException:
        raise
    except Exception as exc:
        await db.rollback()
        raise AppException(422, sync_issue(str(exc))) from exc


async def execute_source(db: AsyncSession, key: str, trigger: str) -> str | None:
    from app.modules.production.fa_feishu_scheduler import FA_SYNC_MODULES, run_fa_sync
    from app.modules.production.mc_feishu_sheets_sync import (
        MC_SYNC_MODULES,
        run_mc_sync,
    )
    from app.modules.production.production_plan_service import sync_config_by_target

    _, group, code = key.split(":", 2)
    async with control.executing(key, trigger) as log:
        if log is None:
            return None
        if group == "book":
            layout = {"MV": MV_WORKBOOK, "LV": LV_WORKBOOK, "FA": book.fa450_layout()}[
                code
            ]
            snapshot = await book.refresh_source(
                db, layout, scheduled=trigger == control.CUSTOM
            )
            log.rows = len(snapshot.rows)
            return None
        spec = next(
            (
                (name, target)
                for specs in _CONNECTIONS.values()
                for _, _, name, target in specs
                if config_key(name, target) == key
            ),
            None,
        )
        if not spec:
            raise AppException(409, "未找到对应的数据源")
        name, target = spec
        names = [name, code] if target == "schedule_excel" else [name]
        config = await db.scalar(
            select(Config)
            .where(
                Config.is_active.is_(True),
                Config.is_deleted.is_(False),
                Config.sync_target == target,
                Config.product_name.in_(names),
            )
            .order_by(Config.updated_at.desc())
            .limit(1)
        )
        if not config:
            raise AppException(409, "该数据源已停用或未配置")
        if group == "ledger" and code == "FA":
            result = await run_fa_sync(FA_SYNC_MODULES, db)
        elif group == "ledger" and code == "MC":
            result = await run_mc_sync(MC_SYNC_MODULES, db)
        else:
            result = await sync_config_by_target(config, db)
        control.record_result(log, result)
        if not log.success:
            await db.rollback()
            raise AppException(422, log.detail or "同步未完成")
        await db.commit()
        return log.detail
