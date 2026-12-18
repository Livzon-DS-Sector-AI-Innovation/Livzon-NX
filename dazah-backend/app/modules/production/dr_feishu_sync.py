"""DR 多拉菌素 — 飞书电子表格同步（过滤萃取工段）"""

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.secrets import decrypt_secret
from app.modules.production.dr_chromatography_sync import sync_dr_chromatography
from app.modules.production.dr_fourth_refinement_sync import sync_dr_fourth_refinement
from app.modules.production.dr_refinement_sync import sync_dr_refinement
from app.modules.production.dr_second_refinement_sync import sync_dr_second_refinement
from app.modules.production.dr_third_refinement_sync import sync_dr_third_refinement
from app.modules.production.feishu_sheet_source import (
    is_empty_sheet_row,
    read_text_sheet,
    sheet_cell,
    sheet_number,
)
from app.modules.production.production_feishu_models import ProductionFeishuConfig

logger = logging.getLogger(__name__)

DR_PRODUCT = "多拉菌素"
SHEET_RANGE = "A4:AH5000"
DATA_START_ROW = 4

COL = {
    "tank_date": 0,
    "batch_no": 1,
    "tank_no": 2,
    "handover_unit": 3,
    "handover_volume": 4,
    "product_qty": 5,
    "actual_product_qty": 6,
    "handover_product_qty": 7,
    "bacteria_plates": 8,
    "feeding_time": 9,
    "extraction_batch_no": 10,
    "feeding_plates": 11,
    "extraction_pq": 12,
    "filtrate_tank": 13,
    "filtrate_volume": 14,
    "filtrate_potency": 15,
    "filtrate_pq": 16,
    "total_qty": 17,
    "fl_yield": 18,
    "single_yield": 19,
    "dw_volume": 20,
    "dw_potency": 21,
    "dw_pq": 22,
    "impurity_6": 23,
    "impurity_1": 24,
    "impurity_2": 25,
    "impurity_7": 26,
    "impurity_3": 27,
    "impurity_4": 28,
    "impurity_5": 29,
    "rrt_068": 30,
    "unknown_max": 31,
    "total_impurities": 32,
    "purity": 33,
}

IMPURITY_MAP = {
    "rrt_068": "rrt_068",
    "unknown_max": "unknown_max_single",
    "total_impurities": "total_impurities",
}

# ── 工具 ─────────────────────────────────────────────────


def _i(row: list[str], key: str) -> int | None:
    s = sheet_cell(row, COL[key])
    if not s or s == "-":
        return None
    try:
        return int(float(s))
    except (ValueError, TypeError):
        return None


# ═══════════════════════════════════════════════════════════
# 同步主逻辑
# ═══════════════════════════════════════════════════════════


async def sync_dr_extraction(
    config: ProductionFeishuConfig, session: AsyncSession
) -> dict[str, Any]:
    app_secret = decrypt_secret(config.encrypted_app_secret)
    logger.info("[DR同步] 读取飞书表格...")
    rows = await read_text_sheet(
        app_id=config.app_id,
        app_secret=app_secret,
        spreadsheet_token=config.bitable_app_token,
        sheet_id=config.table_id,
        cell_range=SHEET_RANGE,
    )

    stats = {
        "created_batches": 0,
        "created_tanks": 0,
        "created_extractions": 0,
        "created_filtrates": 0,
        "updated_batches": 0,
        "updated_tanks": 0,
        "updated_extractions": 0,
        "updated_filtrates": 0,
        "skipped": 0,
        "errors": 0,
    }

    parent_ids = ("", "", "")
    for ri, row in enumerate(rows, start=DATA_START_ROW):
        if is_empty_sheet_row(row):
            stats["skipped"] += 1
            continue

        numbers = (
            sheet_cell(row, COL["batch_no"]),
            sheet_cell(row, COL["tank_no"]),
            sheet_cell(row, COL["extraction_batch_no"]),
        )
        row_stats = stats.copy()
        try:
            async with session.begin_nested():
                updated_ids = await _sync_extraction_row(
                    session, row, numbers, parent_ids, row_stats
                )
        except (DataError, IntegrityError) as exc:
            batch_no, tank_no, extraction_no = numbers
            batch_id, tank_id, _ = parent_ids
            # Continuation rows cannot inherit an ID from a rejected group.
            if batch_no:
                parent_ids = ("", "", "")
            elif tank_no:
                parent_ids = (batch_id, "", "")
            elif extraction_no:
                parent_ids = (batch_id, tank_id, "")
            logger.warning("[DR同步] 行 %d 写入失败：%s", ri, type(exc).__name__)
            stats["errors"] += 1
        else:
            parent_ids = updated_ids
            stats = row_stats

    return stats


async def _sync_extraction_row(
    session: AsyncSession,
    row: list[str],
    numbers: tuple[str, str, str],
    parent_ids: tuple[str, str, str],
    stats: dict[str, int],
) -> tuple[str, str, str]:
    batch_no, tank_no, extraction_no = numbers
    batch_id, tank_id, extraction_id = parent_ids
    if not batch_no and not batch_id:
        stats["skipped"] += 1
        return parent_ids

    # ─ 1. 批次 ─
    if batch_no:  # 新批次行
        batch_data = {
            "batch_no": batch_no,
            "workshop": "201-3",
            "tank_date": sheet_cell(row, COL["tank_date"]) or None,
        }
        next_batch_id = await _upsert(
            session,
            "production.dr_fermentation_batches",
            batch_data,
            ["batch_no"],
            stats,
            "batches",
        )
        if next_batch_id != batch_id:
            tank_id = extraction_id = ""
        batch_id = next_batch_id

    # ─ 2. 发酵罐 ─
    if tank_no:  # 新罐行
        tank_data = {
            "fermentation_batch_id": batch_id,
            "tank_no": tank_no,
            "handover_unit": sheet_number(row, COL["handover_unit"]),
            "handover_volume": sheet_number(row, COL["handover_volume"]),
            "fermentation_product_qty": sheet_number(row, COL["product_qty"]),
            "actual_product_qty": sheet_number(row, COL["actual_product_qty"]),
            "handover_product_qty": sheet_number(row, COL["handover_product_qty"]),
            "bacteria_residue_plates": _i(row, "bacteria_plates"),
        }
        next_tank_id = await _upsert(
            session,
            "production.dr_fermentation_tanks",
            tank_data,
            ["tank_no", "fermentation_batch_id"],
            stats,
            "tanks",
        )
        if next_tank_id != tank_id:
            extraction_id = ""
        tank_id = next_tank_id

    if not tank_id:
        stats["skipped"] += 1
        return batch_id, tank_id, extraction_id

    # ─ 3. 萃取批次 ─
    if extraction_no:  # 新萃取行
        extr_data = {
            "fermentation_tank_id": tank_id,
            "feeding_time": sheet_cell(row, COL["feeding_time"]) or None,
            "extraction_batch_no": extraction_no,
            "feeding_plates": _i(row, "feeding_plates"),
            "extraction_product_qty": sheet_number(row, COL["extraction_pq"]),
            "total_qty": sheet_number(row, COL["total_qty"]),
            "fermentation_liquid_yield": sheet_number(row, COL["fl_yield"]),
            "single_batch_yield": sheet_number(row, COL["single_yield"]),
        }
        extraction_id = await _upsert(
            session,
            "production.dr_extractions",
            extr_data,
            ["extraction_batch_no", "fermentation_tank_id"],
            stats,
            "extractions",
        )

    if not extraction_id:
        stats["skipped"] += 1
        return batch_id, tank_id, extraction_id

    # ─ 4. 滤液 ─
    ft = sheet_cell(row, COL["filtrate_tank"])
    if ft:
        filtr_data = {
            "extraction_id": extraction_id,
            "tank_no": ft,
            "volume": sheet_number(row, COL["filtrate_volume"]),
            "potency": sheet_number(row, COL["filtrate_potency"]),
            "product_qty": sheet_number(row, COL["filtrate_pq"]),
            "dilute_wash_volume": sheet_number(row, COL["dw_volume"]),
            "dilute_wash_potency": sheet_number(row, COL["dw_potency"]),
            "dilute_wash_product_qty": sheet_number(row, COL["dw_pq"]),
        }
        await _upsert(
            session,
            "production.dr_filtrates",
            filtr_data,
            ["extraction_id", "tank_no"],
            stats,
            "filtrates",
        )

    # ─ 5. 杂质（仅在该行有值时更新） ─
    if batch_id:
        imp_updates: dict[str, Any] = {}
        imp_params: dict[str, Any] = {}
        for field in [
            "impurity_6",
            "impurity_1",
            "impurity_2",
            "impurity_7",
            "impurity_3",
            "impurity_4",
            "impurity_5",
            "rrt_068",
            "unknown_max",
            "total_impurities",
            "purity",
        ]:
            val = sheet_number(row, COL[field])
            if val is not None:
                db_col = IMPURITY_MAP.get(field, field)
                imp_updates[db_col] = val
                imp_params[db_col] = val
        if imp_updates:
            set_sql = ", ".join(f"{k} = :{k}" for k in imp_updates)
            imp_params["bid"] = batch_id
            await session.execute(
                text(
                    f"UPDATE production.dr_fermentation_batches SET {set_sql} WHERE id = :bid"  # noqa: E501
                ),
                imp_params,
            )

    return batch_id, tank_id, extraction_id


# ── upsert 通用函数 ──────────────────────────────────────


async def _upsert(
    session: AsyncSession,
    table: str,
    data: dict[str, Any],
    unique_keys: list[str],
    stats: dict[str, Any],
    stat_key: str,
) -> str:
    """按 unique_keys 去重 upsert，返回记录 UUID"""
    # 查现有
    where = " AND ".join(f"{k} = :{k}" for k in unique_keys)
    params = {k: data[k] for k in unique_keys}
    result = await session.execute(
        text(f"SELECT id FROM {table} WHERE {where} AND is_deleted = false"),
        params,
    )
    row = result.fetchone()

    if row:
        rid = str(row[0])
        set_parts = []
        up_params = {}
        for k, v in data.items():
            if k not in unique_keys and v is not None:
                set_parts.append(f"{k} = :{k}")
                up_params[k] = v
        if set_parts:
            up_params["id"] = rid
            await session.execute(
                text(f"UPDATE {table} SET {', '.join(set_parts)} WHERE id = :id"),
                up_params,
            )
        stats[f"updated_{stat_key}"] += 1
        return rid
    else:
        cols = ", ".join(data.keys())
        vals = ", ".join(f":{k}" for k in data)
        await session.execute(
            text(
                f"INSERT INTO {table} (id, {cols}) VALUES (gen_random_uuid(), {vals})"
            ),
            data,
        )
        # 再次查询获取新 ID
        result2 = await session.execute(
            text(f"SELECT id FROM {table} WHERE {where} AND is_deleted = false"),
            {k: data[k] for k in unique_keys},
        )
        rid = str(result2.scalar_one())
        stats[f"created_{stat_key}"] += 1
        return rid


# ── DR 电子表格台账全量同步（201-3 各工段） ─────────────────
DrSheetSync = Callable[
    [ProductionFeishuConfig, AsyncSession], Awaitable[dict[str, Any]]
]
DR_LEDGER_STEPS: dict[str, tuple[str, DrSheetSync]] = {
    "dr_extraction": ("extraction", sync_dr_extraction),
    "dr_refinement": ("first_refinement", sync_dr_refinement),
    "dr_second_refinement": ("second_refinement", sync_dr_second_refinement),
    "dr_third_refinement": ("third_refinement", sync_dr_third_refinement),
    "dr_fourth_refinement": ("fourth_refinement", sync_dr_fourth_refinement),
    "dr_chromatography": ("chromatography", sync_dr_chromatography),
}


async def sync_dr_sheet(
    target: str, config: ProductionFeishuConfig, session: AsyncSession
) -> dict[str, Any]:
    _, handler = DR_LEDGER_STEPS[target]
    key = func.hashtextextended(f"production.dr_sheet:{target}", 0)
    await session.execute(select(func.pg_advisory_xact_lock(key)))
    return await handler(config, session)


async def sync_dr_ledger(
    config: ProductionFeishuConfig, session: AsyncSession
) -> dict[str, Any]:
    """同步 201-3 多拉菌素电子表格台账的全部工段。

    各工段使用独立保存点。调用方提交成功工段，失败工段只回滚自身写入。
    """
    results: dict[str, dict[str, Any]] = {}
    for target, (name, _) in DR_LEDGER_STEPS.items():
        try:
            async with session.begin_nested():
                results[name] = await sync_dr_sheet(target, config, session)
        except Exception as exc:
            error = type(exc).__name__
            logger.error("[DR同步] 工段 %s 已回滚：%s", target, error)
            results[name] = {"error": f"DR 工段同步失败（{error}）"}
    return results


# ── DR 定时同步调度 ──────────────────────────────────────


async def run_dr_sync(session: AsyncSession) -> dict[str, Any]:
    """遍历 DR 全部启用配置并同步（对齐 MC/FA 的 run_*_sync 统一入口）。

    注意：sync_dr_extraction 会顺带 upsert dr_fermentation_batches（发酵批次），
    因此无需单独的发酵批次同步配置；定时跑本函数即可让发酵批次持续更新。
    """
    from app.modules.production.production_plan_service import sync_config_by_target

    model = ProductionFeishuConfig
    eligible = (
        model.product_name == DR_PRODUCT,
        model.is_active.is_(True),
        model.is_deleted.is_(False),
    )
    configs = (
        await session.execute(
            select(model.id, model.sync_target)
            .where(*eligible)
            .order_by(model.sync_target)
        )
    ).all()
    if not configs:
        logger.warning("[DR同步] 未找到多拉菌素的飞书同步配置")
        return {"error": "未找到多拉菌素飞书同步配置"}

    results: dict[str, Any] = {}
    for config_id, target in configs:
        try:
            config = await session.scalar(
                select(model).where(
                    model.id == config_id, model.sync_target == target, *eligible
                )
            )
            if config is None:
                continue
            from app.modules.production.sync_keys import config_key
            from app.shared import sync_control as control

            async with control.executing(
                config_key(DR_PRODUCT, target), control.DEFAULT
            ) as log:
                if log is None:
                    continue
                stats = await sync_config_by_target(config, session)
                control.record_result(log, stats)
                if log.success:
                    await session.commit()
                    logger.info("[DR同步] 配置 %s 已提交：%s", config_id, target)
                else:
                    await session.rollback()
        except Exception as exc:
            await session.rollback()
            error = type(exc).__name__
            logger.error("[DR同步] 配置 %s（%s）同步失败：%s", config_id, target, error)
            results[target] = {"error": f"DR 配置同步失败（{error}）"}
        else:
            results[target] = stats
    return results


async def run_scheduled_dr_sync() -> None:
    from app.core.database import async_session_factory

    async with async_session_factory() as session:
        results = await run_dr_sync(session)
    errors = [
        target
        for target, stats in results.items()
        if isinstance(stats, dict)
        and (
            "error" in stats
            or any(
                isinstance(step, dict) and "error" in step for step in stats.values()
            )
        )
    ]
    if errors:
        logger.warning("[DR飞书同步] %d 个同步目标失败: %s", len(errors), errors)
