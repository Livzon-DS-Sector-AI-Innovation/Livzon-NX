"""飞书 → decolor1 全量同步（INSERT/UPDATE/DELETE）"""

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
    "陶瓷膜滤液进料体积/重量": "feed_volume",
    "进料效价": "feed_titer",
    "脱色活性炭/树脂型号": "carbon_type",
    "投加量（料液比例）": "dosage",
    "搅拌转速（rpm）": "stirring_speed",
    "脱色温度（℃）": "decolor_temp",
    "保温吸附时长（min）": "holding_time",
    "终点透光率/色度": "endpoint_transmittance",
    "脱色后料液总量": "decolor_volume",
    "脱色前色度": "color_before",
    "脱色后色度": "color_after",
    "色素去除率": "color_removal_rate",
    "重金属检测数据": "heavy_metal",
    "蛋白杂质检测数据": "protein_impurity",
    "透光率检测数据": "transmittance_data",
    "活性炭残渣量": "carbon_residue",
    "批次号": "batch_no",
}
NUMBER_FIELDS = {
    "feed_titer",
    "stirring_speed",
    "decolor_temp",
    "holding_time",
    "color_removal_rate",
}
DATE_FIELDS: set[str] = set()
TABLE = "decolor1"


async def sync_decolor1(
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
