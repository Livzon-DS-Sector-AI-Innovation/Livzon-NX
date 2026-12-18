"""Workshop-scoped summaries of the existing inspection and repair mirrors."""

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.exceptions import ForbiddenException
from app.modules.equipment.models.inspection_feishu_config import (
    EquipmentInspectionFeishuConfig,
)
from app.modules.equipment.models.inspection_feishu_mirror import (
    EquipmentInspectionFeishuSyncState,
)
from app.modules.equipment.models.repair_ledger import (
    RepairFeishuConfig,
    RepairSyncState,
)
from app.modules.equipment.service import inspection_feishu_config, workshop
from app.modules.equipment.workshop_codes import WorkshopCode
from app.platform.identity.data_scope import current_page_visible_sections
from app.shared import sync_control as control
from app.shared.feishu_sync_status import (
    FeishuSyncSource,
    SyncChange,
    SyncObservation,
    sync_issue,
)
from app.shared.schemas import ApiResponseEnvelope

router = APIRouter()
_TABLES = {"today": "今日巡检", "history": "历史巡检", "devices": "设备清单"}


def _observation(
    row: EquipmentInspectionFeishuSyncState | RepairSyncState,
) -> SyncObservation:
    key = row.table_key if isinstance(row, EquipmentInspectionFeishuSyncState) else ""
    failed = row.last_status == "failed"
    return SyncObservation(
        label=_TABLES.get(key, "检修记录"),
        at=row.last_run_at or row.last_synced_at,
        result="failed" if failed else "success",
        rows=None if failed else row.total_rows,
        issue=sync_issue(row.last_message) if failed else None,
    )


async def _sources(db: AsyncSession, *, inspection: bool) -> list[FeishuSyncSource]:
    allowed = current_page_visible_sections.get()
    shops = [
        s
        for s in await workshop.list_enabled(db)
        if allowed is None or s.code in allowed
    ]
    codes = [s.code for s in shops]
    if not codes:
        return []
    config = EquipmentInspectionFeishuConfig if inspection else RepairFeishuConfig
    state = EquipmentInspectionFeishuSyncState if inspection else RepairSyncState
    enabled = {
        code: active
        for code, active in (
            await db.execute(
                select(config.workshop_code, config.is_enabled).where(
                    config.workshop_code.in_(codes), config.is_deleted.is_(False)
                )
            )
        ).all()
    }
    default = inspection_feishu_config.DEFAULT_WORKSHOP_CODE
    if inspection and default in codes and default not in enabled:
        if (await inspection_feishu_config.get_effective_config(db, default)).enabled:
            enabled[default] = True
    records: dict[str, list[SyncObservation]] = {}
    for row in await db.scalars(
        select(state)
        .where(
            state.workshop_code.in_(codes),
            state.is_deleted.is_(False),
            state.last_status.in_(["success", "failed"]),
        )
        .order_by(state.last_run_at.desc().nulls_last())
    ):
        assert isinstance(row, (EquipmentInspectionFeishuSyncState, RepairSyncState))
        records.setdefault(row.workshop_code, []).append(_observation(row))
    sources = []
    for shop in shops:
        source = FeishuSyncSource(
            category="巡检" if inspection else "检修",
            code=shop.code,
            name=shop.name,
            cadence="每 5 分钟" if inspection else "每 30 分钟",
            state="missing" if shop.code not in enabled else "disabled",
        )
        if enabled.get(shop.code):
            source.automatic = True
            source.minutes = 5 if inspection else 30
            source.records = records.get(shop.code, [])
            failure = next((r for r in source.records if r.result == "failed"), None)
            if failure:
                source.state = "failed"
                source.issue = f"{failure.label} · {failure.issue}"
            elif not source.records:
                source.state = "configured"
            elif inspection and len(source.records) < len(_TABLES):
                source.state = "partial"
                source.issue = "部分巡检表暂无同步结果"
            else:
                source.state = "success"
        sources.append(source)
    group = "inspection" if inspection else "maintenance"
    await control.enrich(db, {f"equipment:{group}:{r.code}": r for r in sources})
    return sources


@router.get("/inspection/feishu/sync-overview", summary="各车间巡检飞书同步概况")
async def inspection_overview(
    db: AsyncSession = Depends(get_db),
) -> ApiResponseEnvelope[list[FeishuSyncSource]]:
    return ApiResponseEnvelope(data=await _sources(db, inspection=True))


@router.get("/repair/sync-overview", summary="各车间检修飞书同步概况")
async def maintenance_overview(
    db: AsyncSession = Depends(get_db),
) -> ApiResponseEnvelope[list[FeishuSyncSource]]:
    return ApiResponseEnvelope(data=await _sources(db, inspection=False))


async def _set(
    db: AsyncSession, code: str, body: SyncChange, *, inspection: bool
) -> ApiResponseEnvelope[bool]:
    if current_page_visible_sections.get() is not None:
        raise ForbiddenException("当前授权范围不允许修改同步策略")
    rows = await _sources(db, inspection=inspection)
    source = next((s for s in rows if s.code == code), None)
    if source is None:
        raise ForbiddenException("无该车间权限")
    group = "inspection" if inspection else "maintenance"
    await control.change(db, f"equipment:{group}:{code}", source, body)
    return ApiResponseEnvelope(data=True)


@router.put("/inspection/feishu/sync-policy/{code}", summary="设置车间巡检同步策略")
async def set_inspection(
    code: WorkshopCode, body: SyncChange, db: AsyncSession = Depends(get_db)
) -> ApiResponseEnvelope[bool]:
    return await _set(db, code, body, inspection=True)


@router.put("/repair/sync-policy/{code}", summary="设置车间检修同步策略")
async def set_repair(
    code: WorkshopCode, body: SyncChange, db: AsyncSession = Depends(get_db)
) -> ApiResponseEnvelope[bool]:
    return await _set(db, code, body, inspection=False)
