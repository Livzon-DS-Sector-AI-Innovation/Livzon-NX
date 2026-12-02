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
    "日期": "record_date",
    "设备编号": "equipment_no",
    "运行状态": "run_status",
    "异常类型": "abnormal_type",
    "异常描述": "abnormal_desc",
    "处理措施": "action_taken",
    "处理结果": "action_result",
    "处理人": "handler",
    "恢复时间": "restore_time",
    "备注": "remarks",
}
NUMBER_FIELDS: set[str] = set()
DATE_FIELDS = {"record_date", "restore_time"}
TABLE = "ceramic_equipment_logs"


async def sync_ceramic_equip(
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

        return mapped if mapped.get("equipment_no") else None

    stats = await sync_owned_snapshot(config, session, table=TABLE, project=project)
    return stats
