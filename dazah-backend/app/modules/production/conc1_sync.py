"""飞书 → conc1 全量同步（INSERT/UPDATE/DELETE）"""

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
    "板框滤清液进料体积(L)": "feed_volume",
    "板框滤清液进料效价(U/mL)": "feed_titer",
    "板框滤清液进料温度(℃)": "feed_temp",
    "浓缩真空度(MPa)": "vacuum_degree",
    "蒸发温度(℃)": "evap_temp",
    "蒸汽压力(MPa)": "steam_pressure",
    "浓缩时长(h)": "conc_duration",
    "冷凝水产出量(L)": "condensate_volume",
    "浓缩终点比重(g/cm³)": "endpoint_density",
    "浓缩终点折光(%)": "endpoint_refraction",
    "浓缩终点体积(L)": "endpoint_volume",
    "浓缩后料液重量(kg)": "conc_weight",
    "浓缩后料液体积(L)": "conc_volume",
    "浓缩后效价(U/mL)": "conc_titer",
    "浓缩倍数(倍)": "conc_factor",
    "蒸发损耗量(L)": "evap_loss",
    "釜壁粘壁残料量(L)": "wall_residue",
    "浓缩收率(%)": "conc_yield",
    "备注": "remarks",
}
NUMBER_FIELDS = {
    "feed_titer",
    "feed_temp",
    "vacuum_degree",
    "evap_temp",
    "steam_pressure",
    "conc_duration",
    "endpoint_density",
    "endpoint_refraction",
    "conc_titer",
    "conc_factor",
    "conc_yield",
}
DATE_FIELDS: set[str] = set()
TABLE = "conc1"


async def sync_conc1(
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
        logger.warning(
            "conc1 同步警告：以下 %d 个映射字段在飞书中未找到数据：%s",
            len(unmatched),
            unmatched,
        )

    return {**stats, "unmatched_fields": unmatched}
