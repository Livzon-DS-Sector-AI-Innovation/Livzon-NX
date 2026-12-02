"""DR 多拉菌素 — 二次精制岗位飞书电子表格同步"""
import logging
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.secrets import decrypt_secret
from app.modules.production.feishu_sheet_source import (
    is_empty_sheet_row,
    read_text_sheet,
    sheet_cell,
    sheet_number,
)
from app.modules.production.production_feishu_models import ProductionFeishuConfig

logger = logging.getLogger(__name__)

REFINEMENT_SHEET = "4UmRTh"  # 二次精制台账
SHEET_RANGE = "A4:AB5000"  # 28 列
DATA_START_ROW = 4  # 第1行大标题，第2行分组表头，第3行字段表头，数据从第4行开始

COL = {
    "fl_batch_no": 0,
    "production_date": 1,
    "refinement_batch_no": 2,
    "feed_batch_no": 3,
    "feed_weight_kg": 4,
    "feed_pure_kg": 5,
    "product_weight_kg": 6,
    "product_content": 7,
    "product_dry_loss": 8,
    "product_pure_kg": 9,
    "batch_yield": 10,
    "remarks": 11,
    "recovery_powder_weight_kg": 12,
    "recovery_powder_pure_kg": 13,
    "mother_liquor_unit": 14,
    "mother_liquor_volume": 15,
    "mother_liquor_product_kg": 16,
    "impurity_6": 17,
    "impurity_1": 18,
    "impurity_2": 19,
    "impurity_7": 20,
    "impurity_3": 21,
    "impurity_4": 22,
    "impurity_5": 23,
    "rrt_068": 24,
    "unknown_max_single": 25,
    "total_impurities": 26,
    "purity": 27,
}

# 发酵液批号、生产日期、生产批号均为合并单元格（空值沿用上一个）
MERGE_KEYS = ["fl_batch_no", "production_date", "refinement_batch_no"]

# 字符串类型明细列（按文本读取，不做 float 转换）
STRING_COLS: set[str] = {"feed_batch_no", "remarks"}

# ═══════════════════════════════════════════════════════════
# 同步主逻辑
# ═══════════════════════════════════════════════════════════


async def sync_dr_second_refinement(
    config: ProductionFeishuConfig, session: AsyncSession
) -> dict[str, Any]:
    app_secret = decrypt_secret(config.encrypted_app_secret)
    logger.info("[DR二次精制同步] 读取飞书表格...")
    rows = await read_text_sheet(
        app_id=config.app_id,
        app_secret=app_secret,
        spreadsheet_token=config.bitable_app_token,
        sheet_id=REFINEMENT_SHEET,
        cell_range=SHEET_RANGE,
    )

    stats = {"created": 0, "skipped": 0, "errors": 0}

    # 合并单元格继承
    inherited: dict[str, str] = {}
    data_rows: list[dict[str, Any]] = []

    for ri, row in enumerate(rows):
        if is_empty_sheet_row(row):
            stats["skipped"] += 1
            continue

        try:
            # 合并单元格继承：空值沿用上一个
            for key in MERGE_KEYS:
                val = sheet_cell(row, COL[key])
                if val:
                    inherited[key] = val

            if not inherited.get("refinement_batch_no"):
                stats["skipped"] += 1
                continue

            data: dict[str, Any] = {"row_no": ri + DATA_START_ROW}
            for key in COL:
                if key in MERGE_KEYS:
                    data[key] = inherited.get(key)
                elif key in STRING_COLS:
                    data[key] = sheet_cell(row, COL[key]) or None
                else:
                    data[key] = sheet_number(row, COL[key])

            data_rows.append(data)
        except Exception as e:
            logger.warning(f"[DR二次精制同步] 行 {ri + DATA_START_ROW}: {e}")
            stats["errors"] += 1

    # 全量重建：先清空旧数据，再按飞书原始行序逐行插入（不做去重，忠实保留每一行）
    if data_rows:
        await session.execute(text("DELETE FROM production.dr_second_refinement"))
        for data in data_rows:
            cols = ", ".join(data.keys())
            vals = ", ".join(f":{k}" for k in data)
            await session.execute(
                text(
                    f"INSERT INTO production.dr_second_refinement "
                    f"(id, {cols}) VALUES (gen_random_uuid(), {vals})"
                ),
                data,
            )
            stats["created"] += 1

    logger.info("[DR二次精制同步] 完成: %s", stats)
    return stats
