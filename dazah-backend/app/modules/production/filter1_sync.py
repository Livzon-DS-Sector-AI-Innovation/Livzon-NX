"""飞书 → filter1 全量同步（INSERT/UPDATE/DELETE）"""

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
    "批次号": "batch_no",
    "脱色液进料总量": "feed_volume",
    "进料 pH 值": "feed_ph",
    "进料温度(℃)": "feed_temp",
    "进料效价(U/mL)": "feed_titer",
    "板框压力(MPa)": "filter_pressure",
    "进料流量(L/h)": "feed_flow",
    "过滤总时长(h)": "filter_duration",
    "滤布编号(-)": "cloth_no",
    "滤清液总量(L)": "filtrate_volume",
    "滤清液效价(U/mL)": "filtrate_titer",
    "滤饼（炭渣）湿重(kg)": "cake_wet_weight",
    "滤饼（炭渣）干重(kg)": "cake_dry_weight",
    "滤饼残留效价(U/g)": "cake_residue_titer",
    "板框管道残留量(L)": "pipe_residue",
    "滤饼含水率(%)": "cake_moisture",
    "过滤收率(%)": "filter_yield",
    "备注": "remarks",
}
NUMBER_FIELDS = {
    "feed_ph",
    "feed_temp",
    "feed_titer",
    "filter_pressure",
    "feed_flow",
    "filter_duration",
    "filtrate_titer",
    "cake_residue_titer",
    "cake_moisture",
    "filter_yield",
}
DATE_FIELDS: set[str] = set()
TABLE = "filter1"


async def sync_filter1(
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
            "filter1 同步警告：以下 %d 个映射字段在飞书中未找到数据：%s",
            len(unmatched),
            unmatched,
        )

    return {**stats, "unmatched_fields": unmatched}
