"""DR 多拉菌素 — 层析及一次结晶岗位飞书电子表格同步"""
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

DR_PRODUCT = "多拉菌素"
CHROMATOGRAPHY_SHEET = "1FecyZ"  # 层析及一次结晶岗位台账
SHEET_RANGE = "A3:Z5000"
DATA_START_ROW = 3  # 第1行标题，第2行表头，数据从第3行开始

COL = {
    "fl_batch_no": 0,
    "production_date": 1,
    "chromatography_batch_no": 2,
    "column_no": 3,
    "extraction_batch_no": 4,
    "volume_kl": 5,
    "potency_mg_l": 6,
    "product_qty_kg": 7,
    "total_product_qty_kg": 8,
    "column_load_vol_kl": 9,
    "column_load_potency_mg_l": 10,
    "column_load_product_kg": 11,
    "column_load_total_product_kg": 12,
    "elution_volume": 13,
    "elution_unit": 14,
    "elution_product_kg": 15,
    "chromatography_yield": 16,
    "wet_powder_batch_no": 17,
    "wet_powder_weight_kg": 18,
    "wet_powder_content": 19,
    "wet_powder_dry_loss": 20,
    "wet_powder_pure_kg": 21,
    "crystallization_yield": 22,
    "mother_liquor_volume": 23,
    "mother_liquor_content": 24,
    "mother_liquor_product_qty": 25,
}

MERGE_KEYS = [
    "fl_batch_no",
    "production_date",
    "chromatography_batch_no",
    "column_no",
    "extraction_batch_no",
]

# 字符串类型明细列（按文本读取，不做 float 转换）
STRING_COLS = {"wet_powder_batch_no"}

# ═══════════════════════════════════════════════════════════
# 同步主逻辑
# ═══════════════════════════════════════════════════════════


async def sync_dr_chromatography(
    config: ProductionFeishuConfig, session: AsyncSession
) -> dict[str, Any]:
    app_secret = decrypt_secret(config.encrypted_app_secret)
    logger.info("[DR层析同步] 读取飞书表格...")
    rows = await read_text_sheet(
        app_id=config.app_id,
        app_secret=app_secret,
        spreadsheet_token=config.bitable_app_token,
        sheet_id=CHROMATOGRAPHY_SHEET,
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

            if not inherited.get("chromatography_batch_no"):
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
            logger.warning(f"[DR层析同步] 行 {ri + DATA_START_ROW}: {e}")
            stats["errors"] += 1

    # 全量重建：先清空旧数据，再按飞书原始行序逐行插入（不做去重，忠实保留每一行）
    if data_rows:
        await session.execute(text("DELETE FROM production.dr_chromatography_crystal"))
        for data in data_rows:
            cols = ", ".join(data.keys())
            vals = ", ".join(f":{k}" for k in data)
            await session.execute(
                text(
                    f"INSERT INTO production.dr_chromatography_crystal "
                    f"(id, {cols}) VALUES (gen_random_uuid(), {vals})"
                ),
                data,
            )
            stats["created"] += 1

    logger.info("[DR层析同步] 完成: %s", stats)
    return stats
