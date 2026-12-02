"""飞书 → centrifuge1 全量同步（INSERT/UPDATE/DELETE）"""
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
    "浓缩液进料总量(L)": "feed_volume",
    "固含量(%)": "solid_content",
    "进料温度(℃)": "feed_temp",
    "转速(rpm)": "rotation_speed",
    "离心时长(min)": "centrifuge_duration",
    "进料流量(L/h)": "feed_flow",
    "分离温度(℃)": "sep_temp",
    "上清液总量(L)": "supernatant_volume",
    "上清液效价(U/mL)": "supernatant_titer",
    "固体渣重量(kg)": "solid_waste_weight",
    "渣效价(U/g)": "waste_titer",
    "渣含水率(%)": "waste_moisture",
    "离心上清收率(%)": "centrifuge_yield",
    "固体废渣产出量(kg)": "solid_waste_output",
    "备注": "remarks",
}
NUMBER_FIELDS = {
    "solid_content",
    "feed_temp",
    "rotation_speed",
    "centrifuge_duration",
    "feed_flow",
    "sep_temp",
    "supernatant_titer",
    "waste_titer",
    "waste_moisture",
    "centrifuge_yield",
}
DATE_FIELDS: set[str] = set()
TABLE = "centrifuge1"


async def sync_centrifuge1(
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
            "centrifuge1 同步警告：以下 %d 个映射字段在飞书中未找到数据：%s",
            len(unmatched),
            unmatched,
        )

    return {**stats, "unmatched_fields": unmatched}
