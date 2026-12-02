"""飞书 → recrystallize 全量同步"""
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
    "上清液总量(L)": "feed_volume",
    "上清液效价(U/mL)": "feed_titer",
    "溶剂投加量(L)": "solvent_amount",
    "纯水投加量(L)": "water_amount",
    "溶剂配比(V/V)": "solvent_ratio",
    "脱色炭/树脂投加量(%)": "carbon_dosage",
    "升温溶解温度(℃)": "dissolve_temp",
    "保温时间(min)": "holding_time",
    "降温速率(℃/h)": "cooling_rate",
    "终点结晶温度(℃)": "crystal_temp",
    "养晶时长(h)": "crystal_time",
    "结晶液色度(Hazen)": "color_hazen",
    "透光率(%)": "transmittance",
    "晶体粒度(μm)": "crystal_size",
    "母液效价(U/mL)": "mother_liquor_titer",
    "备注": "remarks",
}
NUMBER_FIELDS = {
    "feed_titer",
    "carbon_dosage",
    "dissolve_temp",
    "holding_time",
    "cooling_rate",
    "crystal_temp",
    "crystal_time",
    "color_hazen",
    "transmittance",
    "crystal_size",
    "mother_liquor_titer",
}
DATE_FIELDS: set[str] = set()
TABLE = "recrystallize"


async def sync_recrystallize(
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
            "recrystallize 同步警告：%d 个字段未匹配：%s", len(unmatched), unmatched
        )
    return {**stats, "unmatched_fields": unmatched}
