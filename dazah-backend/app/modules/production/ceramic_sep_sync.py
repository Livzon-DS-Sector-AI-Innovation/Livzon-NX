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
    "日期": "sep_date",
    "批次号": "batch_no",
    "分离阶段": "separation_stage",
    "截留液体积(m³)": "retentate_volume",
    "透过液体积(m³)": "permeate_volume",
    "截留液浓度(g/L)": "retentate_concentration",
    "透过液浓度(g/L)": "permeate_concentration",
    "浓缩倍数": "concentration_factor",
    "操作人": "operator",
    "备注": "remarks",
}
NUMBER_FIELDS = {
    "retentate_volume",
    "permeate_volume",
    "retentate_concentration",
    "permeate_concentration",
    "concentration_factor",
}
DATE_FIELDS = {"sep_date"}
TABLE = "ceramic_material_separations"


async def sync_ceramic_sep(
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
