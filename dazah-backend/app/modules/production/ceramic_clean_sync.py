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
    "日期": "clean_date",
    "膜组件编号": "membrane_no",
    "清洗剂类型": "cleaner_type",
    "清洗剂浓度(%)": "cleaner_concentration",
    "清洗温度(°C)": "clean_temp",
    "清洗时间(min)": "clean_time",
    "清洗压力(MPa)": "clean_pressure",
    "水通量恢复率(%)": "flux_recovery",
    "操作人": "operator",
    "备注": "remarks",
}
NUMBER_FIELDS = {
    "cleaner_concentration",
    "clean_temp",
    "clean_time",
    "clean_pressure",
    "flux_recovery",
}
DATE_FIELDS = {"clean_date"}
TABLE = "ceramic_membrane_cleans"


async def sync_ceramic_clean(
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

        return mapped if mapped.get("membrane_no") else None

    stats = await sync_owned_snapshot(config, session, table=TABLE, project=project)
    return stats
