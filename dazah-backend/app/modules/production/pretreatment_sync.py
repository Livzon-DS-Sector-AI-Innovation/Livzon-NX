"""飞书 → pretreatments 同步服务"""
import logging
from itertools import batched
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.secrets import decrypt_secret
from app.modules.production.feishu_sync_fields import (
    extract_sync_number,
    extract_sync_text,
    parse_sync_date,
)
from app.modules.production.production_feishu_client import (
    ProductionFeishuClient,
    read_record_snapshot,
)
from app.modules.production.production_feishu_models import ProductionFeishuConfig

logger = logging.getLogger(__name__)

# 飞书字段名 → DB列名
FIELD_MAPPING = {
    "序号": "seq_no",
    "批号": "received_batch",
    "进罐发酵液总量": "broth_volume",
    "调酸用酸种类": "acid_type",
    "酸加入体积/重量": "acid_amount",
    "中和终点pH": "neutralize_ph",
    "稀释用水体积": "dilution_water_volume",
    "稀释倍数": "dilution_ratio",
    "升温目标温度": "target_temp",
    "保温时长": "holding_time",
    "升降温曲线": "temp_curve",
    "静置分层时长": "settling_time",
    "静置温度": "settling_temp",
    "搅拌转速": "stirring_speed",
    "搅拌启停时间": "stirring_time",
    "上层清液量": "supernatant_volume",
    "下层菌丝渣重量/体积": "sediment_weight",
    "预处理前效价": "titer_before",
    "预处理后效价": "titer_after",
    "收率": "yield_rate",
    "杂质含量": "impurity_content",
    "预处理损耗": "loss",
    "渣中残留效价": "residue_titer",
}

NUMBER_FIELDS = {
    "seq_no",
    "neutralize_ph",
    "target_temp",
    "settling_temp",
    "titer_before",
    "titer_after",
    "yield_rate",
    "impurity_content",
    "loss",
    "residue_titer",
}
DATE_FIELDS: set[str] = set()


async def sync_pretreatment(
    config: ProductionFeishuConfig, session: AsyncSession
) -> dict[str, Any]:
    app_secret = decrypt_secret(config.encrypted_app_secret)
    client = ProductionFeishuClient(config.app_id, app_secret, config.bitable_app_token)

    snapshot = await read_record_snapshot(client, config.table_id)

    rows = []
    for item in snapshot.values():
        fields = item.get("fields", {})
        mapped: dict[str, Any] = {}
        for feishu_name, db_col in FIELD_MAPPING.items():
            raw = fields.get(feishu_name)
            if raw is None:
                continue
            val: Any
            if db_col in DATE_FIELDS:
                val = extract_sync_text(raw)
                if val is not None:
                    mapped[db_col] = parse_sync_date(val)
                continue
            if db_col in NUMBER_FIELDS:
                val = extract_sync_number(raw)
            else:
                val = extract_sync_text(raw)
            if val is not None:
                mapped[db_col] = val
        if not mapped.get("received_batch"):
            continue
        rows.append(mapped)

    if not rows:
        return {"created": 0, "updated": 0}

    all_cols = sorted(set().union(*(r.keys() for r in rows)))
    for batch in batched(rows, 100):
        params: dict[str, Any] = {}
        values_clauses = []
        for i, row in enumerate(batch):
            vals = ", ".join(f":{c}_{i}" for c in all_cols)
            values_clauses.append(f"(gen_random_uuid(), {vals})")
            for c in all_cols:
                params[f"{c}_{i}"] = row.get(c)

        sql = text(
            f"INSERT INTO production.pretreatments (id, {', '.join(all_cols)}) VALUES "
            + ", ".join(values_clauses)
            + " ON CONFLICT DO NOTHING"
        )
        await session.execute(sql, params)
    return {"created": len(rows), "updated": 0}
