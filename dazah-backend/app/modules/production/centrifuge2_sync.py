"""飞书 → centrifuge2 全量同步"""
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
    "二次浓缩结晶悬浮液进料总量(kg)": "feed_volume",
    "离心转速(rpm)": "rotation_speed",
    "分离时间(min)": "sep_duration",
    "进料流速(L/h)": "feed_flow",
    "精制湿晶体总量(kg)": "crystal_wet_weight",
    "废母液总量(L)": "waste_liquor_volume",
    "母液残留效价(U/mL)": "mother_liquor_titer",
    "湿晶含水率(%)": "crystal_moisture",
    "母液回收量(L)": "liquor_recovery",
    "晶体收率(%)": "crystal_yield",
    "备注": "remarks",
}
NUMBER_FIELDS = {
    "rotation_speed",
    "sep_duration",
    "feed_flow",
    "mother_liquor_titer",
    "crystal_moisture",
    "crystal_yield",
}
DATE_FIELDS: set[str] = set()
TABLE = "centrifuge2"


async def sync_centrifuge2(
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
            "centrifuge2 同步警告：%d 个字段未匹配：%s", len(unmatched), unmatched
        )
    return {**stats, "unmatched_fields": unmatched}
