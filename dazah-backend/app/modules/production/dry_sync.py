"""飞书 → dry 全量同步"""

import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production.feishu_snapshot_sync import sync_owned_snapshot
from app.modules.production.feishu_sync_fields import (
    extract_sync_number,
    extract_sync_text,
    parse_sync_date,
)
from app.modules.production.production_feishu_models import ProductionFeishuConfig

logger = logging.getLogger(__name__)

FIELD_MAPPING = {
    "批次": "batch_no",
    "二次离心湿晶体投料重量(kg)": "feed_weight",
    "湿品含水率(%)": "wet_moisture",
    "烘箱温度(℃)": "oven_temp",
    "真空度(MPa)": "vacuum_degree",
    "干燥时长(h)": "dry_duration",
    "热风风量(m³/h)": "air_flow",
    "翻料间隔时间(min)": "turn_interval",
    "终点水分(%)": "endpoint_moisture",
    "干品总重量(kg)": "dry_weight",
    "干品效价(U/g)": "dry_titer",
    "干品纯度(%)": "dry_purity",
    "烘干飞粉损耗(kg)": "powder_loss",
    "托盘粘料残留(kg)": "tray_residue",
    "干燥收率(%)": "dry_yield",
    "备注": "remarks",
}
NUMBER_FIELDS = {
    "wet_moisture",
    "oven_temp",
    "vacuum_degree",
    "dry_duration",
    "air_flow",
    "turn_interval",
    "endpoint_moisture",
    "dry_titer",
    "dry_purity",
    "dry_yield",
}
DATE_FIELDS: set[str] = set()
TABLE = "dry"


async def sync_dry(
    config: ProductionFeishuConfig, session: AsyncSession
) -> dict[str, Any]:
    matched_fields: set[Any] = set()

    def project(item: dict[str, Any]) -> dict[str, Any] | None:
        fields = item.get("fields", {})
        mapped: dict[str, Any] = {}
        for fn, db_col in FIELD_MAPPING.items():
            raw = fields.get(fn)
            if raw is None:
                continue
            matched_fields.add(fn)
            if db_col in DATE_FIELDS:
                if isinstance(raw, (int, float)):
                    mapped[db_col] = parse_sync_date(raw)
                else:
                    date_text = extract_sync_text(raw)
                    mapped[db_col] = parse_sync_date(date_text) if date_text else None
                continue
            v = (
                extract_sync_number(raw)
                if db_col in NUMBER_FIELDS
                else extract_sync_text(raw)
            )
            if v is not None:
                mapped[db_col] = v
        return mapped if mapped.get("batch_no") else None

    stats = await sync_owned_snapshot(config, session, table=TABLE, project=project)
    unmatched = sorted(set(FIELD_MAPPING.keys()) - matched_fields)
    if unmatched:
        logger.warning("dry 同步警告：%d 个字段未匹配：%s", len(unmatched), unmatched)
    return {**stats, "unmatched_fields": unmatched}
