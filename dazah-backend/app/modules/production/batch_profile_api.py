"""批次全貌查询 API — 跨模块按批号聚合所有记录"""

import logging
from typing import Any

from fastapi import Depends
from sqlalchemy import ScalarResult, select, text, union
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.response import success_response
from app.modules.production.fermentation_models import FermentationRecord
from app.modules.production.models import Batch
from app.modules.production.overview_visibility import PRODUCT_NAMES
from app.modules.production.production_stage_access import (
    FERMENTATION_PAGES,
    production_product_stages,
)
from app.platform.identity.data_scope import current_page_actor, current_page_key
from app.platform.identity.page_permissions import PagePermissionService
from app.shared.module_api import create_module_router
from app.shared.module_registry import MODULES_BY_CODE

logger = logging.getLogger(__name__)
router = create_module_router(MODULES_BY_CODE["production"])


async def _profile_stage_access(
    session: AsyncSession, batch_no: str
) -> tuple[bool, bool]:
    actor = current_page_actor.get()
    if actor is None or actor.role == "admin":
        return True, True
    labels: ScalarResult[str] = await session.scalars(
        union(
            select(FermentationRecord.product_name).where(
                FermentationRecord.batch_no == batch_no
            ),
            select(Batch.product_name).where(Batch.batch_no == batch_no),
            select(Batch.product_code).where(Batch.batch_no == batch_no),
        )
    )
    codes_by_label = {
        **{code: code for code in PRODUCT_NAMES},
        **{name: code for code, name in PRODUCT_NAMES.items()},
    }
    products = {
        codes_by_label[label.strip()]
        for label in labels
        if label and label.strip() in codes_by_label
    }
    page = current_page_key.get() or ""
    if not products:
        if page in FERMENTATION_PAGES:
            return True, False
        return True, True
    grants = await PagePermissionService().effective_grants(session, user=actor)
    stages = [production_product_stages(grants, product) for product in products]
    return all(fermentation for fermentation, _ in stages), all(
        extraction for _, extraction in stages
    )


@router.get("/batch-profile/{batch_no}", summary="批次全貌 — 按批号聚合所有模块记录")
async def get_batch_profile(
    batch_no: str,
    session: AsyncSession = Depends(get_db),
) -> Any:
    """根据批号查询所有关联数据：菌种、发酵、非密事件"""
    result: dict[str, Any] = {
        "batch_no": batch_no,
        "seed_culture": None,
        "fermentation": None,
        "events": [],
    }

    can_ferment, can_extract = await _profile_stage_access(session, batch_no)

    if can_ferment:
        await _load_fermentation_profile(session, batch_no, result)
    result["refinery"] = (
        await _load_extraction_profile(session, batch_no) if can_extract else {}
    )
    if (
        not result["seed_culture"]
        and not result["fermentation"]
        and not any(result["refinery"].values())
    ):
        return success_response(None, message="未找到该批号的相关记录", status_code=404)
    return success_response(result)


async def _load_fermentation_profile(
    session: AsyncSession, batch_no: str, result: dict[str, Any]
) -> None:
    # 1. 菌种记录
    sc_rows = await session.execute(
        text(
            "SELECT * FROM production.seed_cultures WHERE batch_no = :bn AND is_deleted = false"  # noqa: E501
        ),
        {"bn": batch_no},
    )
    sc = sc_rows.mappings().first()
    if sc:
        result["seed_culture"] = {
            k: str(v) if hasattr(v, "isoformat") else v
            for k, v in sc.items()
            if k not in ("created_by", "updated_by", "is_deleted")
            and not k.endswith("_people")
        }

    # 2. 发酵记录
    ferm_rows = await session.execute(
        text(
            "SELECT * FROM production.fermentation_records WHERE batch_no = :bn AND is_deleted = false ORDER BY entry_date DESC"  # noqa: E501
        ),
        {"bn": batch_no},
    )
    ferm_list = []
    for row in ferm_rows:
        cols = ferm_rows.keys()
        ferm_list.append(
            {
                k: str(v) if hasattr(v, "isoformat") else v
                for k, v in zip(cols, row)
                if k not in ("created_by", "updated_by", "is_deleted")
            }
        )
    result["fermentation"] = ferm_list

    # 3. 关联的非密事件（通过发酵记录）
    event_rows = await session.execute(
        text("""
            SELECT DISTINCT e.* FROM production.non_conforming_events e
            JOIN production.nce_batch_links l ON l.nce_id = e.id
            JOIN production.fermentation_records f ON f.id = l.batch_id
            WHERE f.batch_no = :bn AND e.is_deleted = false
            ORDER BY e.event_time DESC
        """),
        {"bn": batch_no},
    )
    events = []
    for row in event_rows:
        cols = event_rows.keys()
        events.append(
            {
                k: str(v) if hasattr(v, "isoformat") else v
                for k, v in zip(cols, row)
                if k not in ("created_by", "updated_by", "is_deleted")
            }
        )
    result["events"] = events


async def _load_extraction_profile(
    session: AsyncSession, batch_no: str
) -> dict[str, list[dict[str, Any]]]:
    # 4. 提炼车间 — 遍历所有关联表
    refinery_tables = {
        "broth_receive": ("production.broth_receives", "received_batch"),
        "pretreatment": ("production.pretreatments", "received_batch"),
        "ceramic_feed": ("production.ceramic_feeds", "batch_no"),
        "ceramic_ops": ("production.ceramic_membrane_ops", "batch_no"),
        "ceramic_clean": ("production.ceramic_membrane_cleans", "membrane_no"),
        "ceramic_sep": ("production.ceramic_material_separations", "batch_no"),
        "ceramic_equip": ("production.ceramic_equipment_logs", "equipment_no"),
        "decolor1": ("production.decolor1", "batch_no"),
    }
    refinery = {}
    for key, (table, col) in refinery_tables.items():
        rows = await session.execute(
            text(
                f"SELECT * FROM {table} WHERE {col} = :bn AND is_deleted = false ORDER BY created_at DESC"  # noqa: E501
            ),
            {"bn": batch_no},
        )
        items = []
        for row in rows:
            cols = rows.keys()
            items.append(
                {
                    k: str(v) if hasattr(v, "isoformat") else v
                    for k, v in zip(cols, row)
                    if k not in ("created_by", "updated_by", "is_deleted")
                }
            )
        refinery[key] = items
    return refinery
