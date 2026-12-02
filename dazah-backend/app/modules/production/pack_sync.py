"""飞书 → pack 全量同步"""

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
    "烘干干品总重量(kg)": "feed_weight",
    "来料批号": "incoming_batch",
    "来料效价(U/g)": "incoming_titer",
    "来料水分(%)": "incoming_moisture",
    "杂质检测报告": "impurity_report",
    "分装规格(kg/桶)": "pack_spec",
    "包装桶数量(桶)": "barrel_count",
    "每桶实际装料重量(kg)": "per_barrel_weight",
    "总包装成品净重(kg)": "total_net_weight",
    "取样复检重量(kg)": "sample_weight",
    "留样重量(kg)": "retain_weight",
    "不合格品重量(kg)": "reject_weight",
    "筛分粉尘损耗(kg)": "screen_loss",
    "分装撒料损耗(kg)": "spill_loss",
    "成品总收率(%)": "total_yield",
    "包装日期": "pack_date",
    "操作人员": "operator",
    "外包装编号": "outer_pack_no",
    "入库数量(kg)": "warehouse_qty",
    "备注": "remarks",
}
NUMBER_FIELDS = {"incoming_titer", "incoming_moisture", "barrel_count", "total_yield"}
DATE_FIELDS: set[str] = set()
TABLE = "pack"


async def sync_pack(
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
        logger.warning("pack 同步警告：%d 个字段未匹配：%s", len(unmatched), unmatched)
    return {**stats, "unmatched_fields": unmatched}
