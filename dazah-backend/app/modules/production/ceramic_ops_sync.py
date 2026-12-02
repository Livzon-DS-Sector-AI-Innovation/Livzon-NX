"""飞书 → ceramic_membrane_ops 全量同步（INSERT/UPDATE/DELETE）"""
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
    "日期": "run_date",
    "批次号": "batch_no",
    "膜组件编号": "membrane_no",
    "运行压力(MPa)": "run_pressure",
    "膜面流速(m/s)": "membrane_velocity",
    "跨膜压差(MPa)": "tmp",
    "运行温度(°C)": "run_temp",
    "渗透通量(L/m²·h)": "permeate_flux",
    "操作人": "operator",
    "备注": "remarks",
}
NUMBER_FIELDS = {
    "run_pressure",
    "membrane_velocity",
    "tmp",
    "run_temp",
    "permeate_flux",
}
DATE_FIELDS = {"run_date"}
TABLE = "ceramic_membrane_ops"


async def sync_ceramic_ops(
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
