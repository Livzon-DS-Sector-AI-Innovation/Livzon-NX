"""飞书 → ceramic_feeds 全量同步（INSERT/UPDATE/DELETE）"""
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production.feishu_snapshot_sync import sync_owned_snapshot
from app.modules.production.feishu_sync_fields import (
    extract_sync_number,
    extract_sync_text,
    parse_sync_date,
)
from app.modules.production.production_feishu_models import ProductionFeishuConfig

FIELD_MAPPING = {
    "日期": "feed_date",
    "批次号": "batch_no",
    "进料体积(m³)": "feed_volume",
    "进料浓度(g/L)": "feed_concentration",
    "进料温度(°C)": "feed_temp",
    "pH值": "ph_value",
    "进料罐号": "tank_no",
    "物料名称": "material_name",
    "操作人": "operator",
    "备注": "remarks",
}
NUMBER_FIELDS = {"feed_volume", "feed_concentration", "feed_temp", "ph_value"}
DATE_FIELDS = {"feed_date"}
TABLE = "ceramic_feeds"


async def sync_ceramic_feed(
    config: ProductionFeishuConfig, session: AsyncSession
) -> dict[str, Any]:
    def project(item: dict[str, Any]) -> dict[str, Any] | None:
        fields = item.get("fields", {})
        mapped: dict[str, Any] = {}

        for fn, db_col in FIELD_MAPPING.items():
            raw = fields.get(fn)
            if raw is None:
                continue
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
    return stats
