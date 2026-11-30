"""
Feishu → seed_cultures sync service.
Maps Feishu field names to seed_cultures columns using predefined mapping.
"""

import json
import logging
from datetime import date, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.secrets import decrypt_secret
from app.modules.production.production_feishu_client import ProductionFeishuClient
from app.modules.production.production_feishu_models import ProductionFeishuConfig

logger = logging.getLogger(__name__)

# 数据库列名 → 飞书字段名候选（第一个在表里存在的生效）。
# 同一套菌种台账在多产品间列名有差异（如多拉菌素配方物料与林可不同），
# 候选按"林可名在前、其他产品变体在后"排列。
FIELD_CANDIDATES: dict[str, tuple[str, ...]] = {
    "batch_no": ("摇瓶批号",),
    "prepare_date": ("配置日期",),
    "glucose_batch": ("葡萄糖/批号",),
    "corn_starch_batch": ("玉米淀粉/批号",),
    "corn_syrup_batch": ("玉米浆/批号",),
    "ammonium_sulfate_batch": ("硫酸铵/批号",),
    "soybean_meal_batch": ("黄豆饼粉/批号",),
    "calcium_carbonate_batch": ("碳酸钙/批号",),
    "maltodextrin_batch": ("麦芽糊精/批号",),
    "cottonseed_meal_batch": ("棉籽饼粉/批号",),
    "yeast_extract_batch": ("酵母浸粉/批号",),
    "dimethylbutyric_acid_batch": ("二甲基丁酸/批号",),
    "antifoam_batch": ("消泡剂/批号",),
    "shaker_operator": ("上摇床人员/复核人",),
    "bottle_washing": ("洗瓶子",),
    "prepare_operator": ("配制操作人/复核人",),
    "sterilization_operator": ("种子消毒人员",),
    "ph_before_adjust": ("调前PH",),
    "ph_after_adjust": ("调后PH",),
    "ph_after_sterilization": ("消后PH",),
    "reducing_sugar": ("还原糖",),
    "total_sugar": ("总糖",),
    "amino_nitrogen": ("氨基氮",),
    "strain_tube_no": ("冻管菌号",),
    "shaker_setup_operator": ("上摇床摆东西人员",),
    "shaker_no": ("摇床编号",),
    "shaker_start_date": ("上摇床日期",),
    "inoculation_operator": ("接种人员/复核人",),
    "tool_no": ("用具编号", "用具"),
    "merge_time": ("并瓶时间",),
    "merge_count": ("并瓶数量(瓶）",),
    "merge_cycle": ("并瓶周期",),
    "merge_ph": ("并瓶PH",),
    "merge_bacteria_density": ("并瓶菌浓",),
    "merge_total_sugar": ("并瓶总糖",),
    "merge_reducing_sugar": ("并瓶还原糖",),
    "merge_amino_nitrogen": ("并瓶氨基氮",),
    "tank_setup_operator": ("进罐摆东西人员",),
    "cylinder_no": ("钢瓶编号",),
    "merge_operator": ("并瓶操作人/复核人",),
    "workshop_inoculation_operator": ("车间接种人员",),
    "tank_remarks": ("备注（罐号）",),
    "tank_yield": ("罐产",),
    "remarks": ("备注",),
}

TYPE_CONVERTERS = {
    "prepare_date": lambda v: _parse_date(v),
    "shaker_start_date": lambda v: _parse_date(v),
    "merge_time": lambda v: _parse_date(v),
    "merge_count": lambda v: int(v) if v else None,
    "ph_before_adjust": lambda v: float(v) if v else None,
    "ph_after_adjust": lambda v: float(v) if v else None,
    "ph_after_sterilization": lambda v: float(v) if v else None,
    "reducing_sugar": lambda v: float(v) if v else None,
    "total_sugar": lambda v: float(v) if v else None,
    "amino_nitrogen": lambda v: float(v) if v else None,
    "merge_ph": lambda v: float(v) if v else None,
    "merge_bacteria_density": lambda v: float(v) if v else None,
    "merge_total_sugar": lambda v: float(v) if v else None,
    "merge_reducing_sugar": lambda v: float(v) if v else None,
    "merge_amino_nitrogen": lambda v: float(v) if v else None,
    "tank_yield": lambda v: float(v) if v else None,
}

# 兼容视图：字段名 → 列（历史引用）；候选结构见 FIELD_CANDIDATES
FIELD_MAPPING = {
    name: col
    for col, candidates in FIELD_CANDIDATES.items()
    for name in candidates
}

STRING_FIELDS = {k for k in FIELD_CANDIDATES if k not in TYPE_CONVERTERS}
DATE_FIELDS = {"prepare_date", "shaker_start_date", "merge_time"}

# 飞书成员类型字段：同步解析 open_id → 姓名+头像，入库为 JSONB 数组；
# 通讯录无权查看的成员回退用表格自带的姓名/头像（见 _resolve_people）
PERSON_FIELDS = {
    "prepare_operator",
    "sterilization_operator",
    "shaker_setup_operator",
    "inoculation_operator",
    "tank_setup_operator",
    "merge_operator",
    "workshop_inoculation_operator",
    "shaker_operator",
    "bottle_washing",
}


def _extract_person_refs(field_value: Any) -> list[dict[str, Any]]:
    """人员字段值 → [{open_id, name, avatar_url}]。

    bitable records 的人员字段形如 [{"id": "ou_x", "name": "张三",
    "avatar_url": "..."}]，表格自带姓名与头像；通讯录接口无权查看的成员
    （如已离职）仍可据此展示。
    """
    if isinstance(field_value, dict):
        entries: list[Any] = [field_value]
    elif isinstance(field_value, list):
        entries = field_value
    else:
        entries = []
    refs: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict) or not entry.get("id"):
            continue
        refs.append(
            {
                "open_id": str(entry["id"]),
                "name": str(entry.get("name") or "").strip(),
                "avatar_url": entry.get("avatar_url") or None,
            }
        )
    return refs


def _extract_person_ids(field_value: Any) -> list[str]:
    """人员字段值 → open_id 列表（bitable records: [{"id": "ou_x"}]）。"""
    return [ref["open_id"] for ref in _extract_person_refs(field_value)]


def _parse_date(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, (int, float)) and v > 0 and v < 1e15:
        return datetime.fromtimestamp(v / 1000).date()
    if isinstance(v, str):
        try:
            return date.fromisoformat(v)
        except ValueError:
            return None
    return v


def _extract_text(field_value: Any) -> str | None:
    if field_value is None:
        return None
    if isinstance(field_value, str):
        return field_value.strip() or None
    if isinstance(field_value, dict):
        return (
            str(field_value.get("name") or field_value.get("text", "")).strip() or None
        )
    if isinstance(field_value, list) and field_value:
        first = field_value[0]
        if isinstance(first, str):
            return first.strip() or None
        if isinstance(first, dict):
            # 人员字段: {"name": "张三"} 或文本字段: {"text": "xxx"}
            return str(first.get("name") or first.get("text", "")).strip() or None
    return str(field_value).strip() or None


def _extract_number(field_value: Any) -> float | None:
    if isinstance(field_value, (int, float)):
        return float(field_value)
    text = _extract_text(field_value)
    if text is None:
        return None
    try:
        return float(text)
    except (ValueError, TypeError):
        return None


async def _resolve_people(
    client: ProductionFeishuClient,
    refs: list[dict[str, Any]],
    cache: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """批量把飞书成员解析为姓名+头像。

    通讯录接口优先（在职成员的当前资料）；接口查不到或无权查看时，
    回退到多维表格人员字段自带的姓名与头像。两边都没有姓名才留空。
    """
    people: list[dict[str, Any]] = []
    for ref in refs:
        open_id = ref["open_id"]
        cached = cache.get(open_id)
        if cached is None:
            cached = {"open_id": open_id, "name": "", "avatar_url": None}
            try:
                data = await client._request(
                    "GET",
                    f"/contact/v3/users/{open_id}",
                    params={"user_id_type": "open_id"},
                )
                user = data.get("user") or {}
                cached["name"] = str(user.get("name") or "")
                avatar = user.get("avatar") or {}
                cached["avatar_url"] = (
                    avatar.get("avatar_240") or avatar.get("avatar_72") or None
                )
            except Exception:  # noqa: BLE001 —— 通讯录权限缺失等，降级用表格自带信息
                logger.warning("seed culture contact resolve failed: %s", open_id)
            cache[open_id] = dict(cached)
        info = dict(cached)
        if not info.get("name"):
            info["name"] = ref.get("name") or ""
        if not info.get("avatar_url"):
            info["avatar_url"] = ref.get("avatar_url") or None
        people.append(info)
    return people


async def sync_seed_culture_to_table(
    config: ProductionFeishuConfig, session: AsyncSession
) -> dict[str, Any]:
    """Sync feishu records to seed_cultures table using bulk upsert."""
    app_secret = decrypt_secret(config.encrypted_app_secret)
    client = ProductionFeishuClient(
        app_id=config.app_id,
        app_secret=app_secret,
        app_token=config.bitable_app_token,
    )

    # Fetch all records from feishu（分页拉全量）
    items: list[dict[str, Any]] = []
    page_token: str | None = None
    while True:
        records_data = await client.list_records(
            config.table_id, page_size=500, page_token=page_token
        )
        raw_items = records_data.get("items") or []
        items.extend(i for i in raw_items if isinstance(i, dict))
        if not records_data.get("has_more"):
            break
        page_token = records_data.get("page_token")
        if not page_token:
            break

    person_cache: dict[str, dict[str, Any]] = {}
    unresolved_people = 0
    rows = []
    # 表内实际字段名 → 每列取第一个命中的候选（不同产品位表列名有差异）
    table_field_names = {
        str(f.get("field_name"))
        for f in await client.list_fields(config.table_id)
        if f.get("field_name")
    }
    effective_mapping = {
        db_col: name
        for db_col, candidates in FIELD_CANDIDATES.items()
        for name in candidates
        if name in table_field_names
    }
    for item in items:
        fields = item.get("fields", {})
        mapped: dict[str, Any] = {"product_name": config.product_name or ""}
        for db_col, feishu_name in effective_mapping.items():
            raw = fields.get(feishu_name)
            if raw is None:
                continue
            if db_col in DATE_FIELDS:
                # 日期字段：数字（时间戳）直接解析，文本先提取再解析
                if isinstance(raw, (int, float)):
                    mapped[db_col] = _parse_date(raw)
                else:
                    date_value = _extract_text(raw)
                    if date_value is not None:
                        mapped[db_col] = _parse_date(date_value)
                continue
            if db_col in PERSON_FIELDS:
                refs = _extract_person_refs(raw)
                if not refs:
                    continue
                people = await _resolve_people(client, refs, person_cache)
                unresolved_people += sum(1 for p in people if not p.get("name"))
                mapped[f"{db_col}_people"] = people
                continue
            val: Any
            if db_col in STRING_FIELDS:
                val = _extract_text(raw)
            else:
                val = _extract_number(raw)
            if val is not None:
                conv: Any = TYPE_CONVERTERS.get(db_col)
                mapped[db_col] = conv(val) if conv else val
        if not mapped.get("batch_no"):
            continue
        rows.append(mapped)

    # 飞书表可能存在同批号多行（历史编辑遗留）：按 (批号, 产品) 去重，
    # 保留靠后的行（视为最新编辑），避免批量 upsert 同行二冲突
    dedup: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        dedup[(row["batch_no"], row.get("product_name") or "")] = row
    duplicate_count = len(rows) - len(dedup)
    if duplicate_count:
        logger.warning(
            "seed culture sync: %d duplicate batch rows deduped", duplicate_count
        )
    rows = list(dedup.values())

    if not rows:
        return {
            "created": 0,
            "updated": 0,
            "person_unresolved": 0,
            "duplicates_deduped": duplicate_count,
        }

    # 收集所有行中的列名（第一行可能字段不全）
    all_cols_set: set[Any] = set()
    for row in rows:
        all_cols_set.update(row.keys())
    cols = sorted(all_cols_set)  # 确保每次查询顺序一致

    # Re-structure: one flat dict with indexed param names；
    # JSONB 人员列以 json.dumps 传参 + 显式 ::jsonb cast
    person_columns = {f"{field}_people" for field in PERSON_FIELDS}
    params: dict[str, Any] = {}
    for i, row in enumerate(rows):
        for c in cols:
            value = row.get(c)
            if c in person_columns and value is not None:
                value = json.dumps(value, ensure_ascii=False)
            params[f"{c}_{i}"] = value

    values_clauses = []
    for i in range(len(rows)):
        vals = ", ".join(
            f"CAST(:{c}_{i} AS jsonb)" if c in person_columns else f":{c}_{i}"
            for c in cols
        )
        values_clauses.append(f"(gen_random_uuid(), {vals})")

    all_cols = "id, " + ", ".join(cols)
    update_set = ", ".join(
        f"{c} = EXCLUDED.{c}" for c in cols if c not in ("batch_no", "product_name")
    )

    sql = (
        f"INSERT INTO production.seed_cultures ({all_cols}) VALUES "
        + ", ".join(values_clauses)
        + f" ON CONFLICT (batch_no, product_name) WHERE is_deleted = false DO UPDATE SET {update_set}"  # noqa: E501
    )

    await session.execute(text(sql), params)
    return {
        "created": len(rows),
        "updated": 0,
        "person_unresolved": unresolved_people,
        "duplicates_deduped": duplicate_count,
    }
