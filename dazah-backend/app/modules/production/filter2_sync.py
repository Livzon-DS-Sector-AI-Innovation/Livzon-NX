"""飞书 → filter2 全量同步"""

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
    "重结晶脱色悬浮液总进料量(kg)": "feed_volume",
    "过滤压力(MPa)": "filter_pressure",
    "过滤时长(min)": "filter_duration",
    "滤布型号": "cloth_type",
    "晶体滤饼湿重(kg)": "cake_wet_weight",
    "晶体滤饼干重(kg)": "cake_dry_weight",
    "晶体纯度(%)": "crystal_purity",
    "晶体效价(U/g)": "crystal_titer",
    "二次母液滤液总量(L)": "filtrate_volume",
    "母液残留效价(U/mL)": "mother_liquor_titer",
    "滤饼洗涤用水量(L)": "wash_water",
    "洗涤后母液合并量(L)": "combined_liquor",
    "洗涤损失(%)": "wash_loss",
    "备注": "remarks",
}
NUMBER_FIELDS = {
    "filter_pressure",
    "filter_duration",
    "crystal_purity",
    "crystal_titer",
    "mother_liquor_titer",
    "wash_loss",
}
DATE_FIELDS: set[str] = set()
TABLE = "filter2"


async def sync_filter2(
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
            "filter2 同步警告：%d 个字段未匹配：%s", len(unmatched), unmatched
        )
    return {**stats, "unmatched_fields": unmatched}
