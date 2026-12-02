"""飞书 → conc2 全量同步"""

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
    "二次板框母液合并总量(L)": "feed_volume",
    "真空(MPa)": "vacuum_degree",
    "温度(℃)": "evap_temp",
    "蒸汽压力(MPa)": "steam_pressure",
    "浓缩终点折光(%)": "endpoint_refraction",
    "浓缩终点比重": "endpoint_density",
    "二次浓缩液体积(L)": "conc_volume",
    "二次浓缩液效价(U/mL)": "conc_titer",
    "浓缩倍数": "conc_factor",
    "冷凝水量(L)": "condensate_volume",
    "釜底残液(L)": "bottom_residue",
    "挥发损耗(%)": "evap_loss_rate",
    "浓缩收率(%)": "conc_yield",
    "备注": "remarks",
}
NUMBER_FIELDS = {
    "vacuum_degree",
    "evap_temp",
    "steam_pressure",
    "endpoint_refraction",
    "endpoint_density",
    "conc_titer",
    "conc_factor",
    "evap_loss_rate",
    "conc_yield",
}
DATE_FIELDS: set[str] = set()
TABLE = "conc2"


async def sync_conc2(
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
        logger.warning("conc2 同步警告：%d 个字段未匹配：%s", len(unmatched), unmatched)
    return {**stats, "unmatched_fields": unmatched}
