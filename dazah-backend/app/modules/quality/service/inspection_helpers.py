"""Inspection Feishu pages service helpers.

Shared utility functions for operating on Feishu Bitable tables
in quality inspection management.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException, NotFoundException
from app.modules.quality.service import quality_feishu_sync as feishu_sync_service
from app.modules.quality.service.quality_common import _build_page_result
from app.modules.quality.service.quality_feishu_pages import (
    _resolve_runtime_entity,
    _search_entity_records,
)

logger = logging.getLogger(__name__)

_TZ_SH = timezone(timedelta(hours=8))


def resolve_month_range_ms(month: str) -> tuple[int, int]:
    """YYYY-MM -> 东八区当月 [起始毫秒, 次月起始毫秒) 半开区间。

    维保记录列表按「生成日期」月份过滤用（镜像 SQL 与实时兜底共用同一口径）；
    格式非法抛 AppException(400)。
    """
    try:
        year_str, month_str = str(month).strip().split("-")
        year, month_num = int(year_str), int(month_str)
    except (ValueError, AttributeError) as exc:
        raise AppException(
            message="月份格式不正确，应为 YYYY-MM（如 2026-09）", status_code=400
        ) from exc
    if not (1900 < year < 3000) or not (1 <= month_num <= 12):
        raise AppException(
            message="月份格式不正确，应为 YYYY-MM（如 2026-09）", status_code=400
        )
    start = datetime(year, month_num, 1, tzinfo=_TZ_SH)
    end_year = year + (1 if month_num == 12 else 0)
    end = datetime(end_year, month_num % 12 + 1, 1, tzinfo=_TZ_SH)
    return int(start.timestamp() * 1000), int(end.timestamp() * 1000)


# ── Helpers ──


def _normalize(value: Any) -> str | None:
    return feishu_sync_service._normalize_text(value)


def _is_attachment_item(item: Any) -> bool:
    return (
        isinstance(item, dict)
        and bool(item.get("name"))
        and bool(item.get("url") or item.get("tmp_url") or item.get("file_token"))
    )


def _is_person_item(item: Any) -> bool:
    return (
        isinstance(item, dict)
        and bool(item.get("name") or item.get("en_name") or item.get("avatar_url"))
        and bool(item.get("id") or item.get("open_id") or item.get("avatar_url"))
    )


def _smart_normalize_value(value: Any) -> Any:
    """把飞书字段值转成前端可直接渲染的结构。

    附件列表 → [{name, url, file_token, type, size}]（可点击查看）
    url/超链接 → {link, text}（可点击查看）
    人员列表 → [{name, avatar_url, id}]（可展示头像/姓名）
    其余 → 文本
    """
    if isinstance(value, list):
        if value and all(_is_attachment_item(v) for v in value):
            return [
                {
                    "name": v.get("name"),
                    "url": v.get("url") or v.get("tmp_url") or "",
                    "file_token": str(v.get("file_token") or ""),
                    "type": v.get("type") or "",
                    "size": v.get("size"),
                }
                for v in value
            ]
        if value and all(_is_person_item(v) for v in value):
            return [
                {
                    "name": v.get("name") or v.get("en_name") or "",
                    "avatar_url": v.get("avatar_url") or "",
                    "id": str(v.get("id") or v.get("open_id") or ""),
                }
                for v in value
            ]
        return _normalize(value)
    if isinstance(value, dict):
        link = value.get("link")
        # 超链接字段：飞书回读为 {link,text,type}，但部分场景（主字段/公式）
        # 不带 type，因此只要含 link 就按链接结构下发给前端，避免退化成纯文本
        if link:
            return {"link": str(link), "text": str(value.get("text") or link)}
        # 单个人员对象（如 CreatedUser 字段，飞书返回单对象而非数组）→ 人员列表结构
        if _is_person_item(value):
            return [
                {
                    "name": value.get("name") or value.get("en_name") or "",
                    "avatar_url": value.get("avatar_url") or "",
                    "id": str(value.get("id") or value.get("open_id") or ""),
                }
            ]
        return _normalize(value)
    return _normalize(value)


def _parse_dt(value: Any) -> datetime | None:
    return feishu_sync_service._parse_feishu_datetime(value)


def _field(fields: dict[str, Any], entity: Any, name: str) -> Any:
    return feishu_sync_service._get_mapped_field_value(entity, fields, name)


def _dt_iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def _has_visible_field_value(item: dict[str, Any], field_names: list[str]) -> bool:
    """Skip Feishu placeholder rows whose business fields are entirely empty."""
    return any(_normalize(item.get(name)) for name in field_names)


async def _search_entity_records_with_fallback(
    db: AsyncSession,
    entity_code: str,
    *,
    field_names: list[str] | None = None,
) -> list[dict[str, Any]]:
    try:
        return await _search_entity_records(db, entity_code, field_names=field_names)
    except Exception as exc:
        if not field_names:
            raise
        logger.warning(
            (
                "Feishu field-specific search failed for "
                "%s, retrying without field_names: %s"
            ),
            entity_code,
            exc,
        )
        return await _search_entity_records(db, entity_code, field_names=None)


def _base_map(
    record: dict[str, Any],
    entity: Any,
    field_names: list[str],
) -> dict[str, Any]:
    """Generic mapper: extracts each field_name from the Feishu record."""
    fields = record.get("fields") or {}
    modified_at = feishu_sync_service._get_record_modified_at(record)
    created_at = (
        _parse_dt(record.get("created_time")) or modified_at or datetime.now(UTC)
    )

    result: dict[str, Any] = {
        "record_id": str(record.get("record_id") or ""),
        "created_at": _dt_iso(created_at),
        "updated_at": _dt_iso(modified_at or created_at),
    }
    for name in field_names:
        result[name] = _smart_normalize_value(_field(fields, entity, name))
    return result


def _get_link_record_ids(record: dict[str, Any], field_name: str) -> list[str]:
    fields = record.get("fields") or {}
    value = fields.get(field_name)
    if isinstance(value, dict):
        record_ids = value.get("link_record_ids")
        if isinstance(record_ids, list):
            return [str(item) for item in record_ids if item]
    if isinstance(value, list):
        return [str(item) for item in value if item]
    return []


async def _build_items_inventory_index(db: AsyncSession) -> dict[str, dict[str, Any]]:
    from app.modules.quality.service.inspection_items_equipment import ITEMS_FIELDS

    _, entity = await _resolve_runtime_entity(
        db, "qc_items_inventory", direction="pull"
    )
    records = await _search_entity_records(
        db, "qc_items_inventory", field_names=ITEMS_FIELDS
    )
    return {
        str(record.get("record_id") or ""): _base_map(record, entity, ITEMS_FIELDS)
        for record in records
        if record.get("record_id")
    }


def _fill_item_fields_from_inventory(
    item: dict[str, Any],
    record: dict[str, Any],
    inventory_index: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    if item.get("物资名称") and item.get("规格型号"):
        return item

    link_record_ids = _get_link_record_ids(record, "物资名")
    if not link_record_ids:
        return item

    inventory_item = inventory_index.get(link_record_ids[0])
    if not inventory_item:
        return item

    if not item.get("物资名称"):
        item["物资名称"] = inventory_item.get("物资名称") or inventory_item.get(
            "物资名（规格）"
        )
    if not item.get("规格型号"):
        item["规格型号"] = inventory_item.get("规格型号")
    if "当前库存" in item and not item.get("当前库存"):
        item["当前库存"] = inventory_item.get("当前库存")
    return item


def _paginate_items(
    items: list[dict[str, Any]],
    page: int,
    page_size: int,
    field_names: list[str],
) -> dict[str, Any]:
    start = (page - 1) * page_size
    result = _build_page_result(
        items[start : start + page_size], len(items), page, page_size
    )
    result["fields"] = field_names
    return result


async def _list_item_records_with_inventory(
    db: AsyncSession,
    entity_code: str,
    field_names: list[str],
    keyword_fields: list[str],
    *,
    keyword: str | None = None,
    filters: dict[str, str] | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    try:
        _, entity = await _resolve_runtime_entity(db, entity_code, direction="pull")
        records = await _search_entity_records_with_fallback(
            db,
            entity_code,
            field_names=[*field_names, "物资名"],
        )
        inventory_index = await _build_items_inventory_index(db)
        items = [
            _fill_item_fields_from_inventory(
                _base_map(record, entity, field_names),
                record,
                inventory_index,
            )
            for record in records
        ]
        items = [item for item in items if _has_visible_field_value(item, field_names)]
    except Exception as e:
        logger.warning("Feishu list failed for %s: %s", entity_code, e)
        return _build_page_result([], 0, page, page_size)

    if keyword and keyword_fields:
        kw = keyword.lower()
        items = [
            it
            for it in items
            if any(kw in (str(it.get(f) or "")).lower() for f in keyword_fields)
        ]

    if filters:
        for field_key, field_value in filters.items():
            if field_value:
                items = [
                    it for it in items if str(it.get(field_key) or "") == field_value
                ]

    return _paginate_items(items, page, page_size, field_names)


async def _get_item_record_with_inventory(
    db: AsyncSession,
    entity_code: str,
    field_names: list[str],
    record_id: str,
) -> dict[str, Any]:
    _, entity = await _resolve_runtime_entity(db, entity_code, direction="pull")
    records = await _search_entity_records_with_fallback(
        db,
        entity_code,
        field_names=[*field_names, "物资名"],
    )
    inventory_index = await _build_items_inventory_index(db)
    for record in records:
        if str(record.get("record_id") or "") == record_id:
            return _fill_item_fields_from_inventory(
                _base_map(record, entity, field_names),
                record,
                inventory_index,
            )
    raise NotFoundException(resource="飞书记录", resource_id=str(record_id))


async def _list_feishu(
    db: AsyncSession,
    entity_code: str,
    field_names: list[str],
    keyword_fields: list[str] | None = None,
    keyword: str | None = None,
    filters: dict[str, str] | None = None,
    page: int = 1,
    page_size: int = 20,
    sort_field: str = "updated_at",
) -> dict[str, Any]:
    """Generic Feishu list: fetch, map, filter, sort, paginate.

    sort_field 默认按 updated_at 倒序；固体/液体/成品等检验页传 "批号"，
    与镜像主路径的批号倒序保持一致（默认值不改动物品库存等其它调用方）。
    """
    try:
        _, entity = await _resolve_runtime_entity(db, entity_code, direction="pull")
        # NOTE: 不将 field_names 传给飞书 API
        # 搜索，因为硬编码的字段名可能与飞书表实际字段名
        # 存在细微差异（空格、标点等），导致飞书 API 返回空字段。
        # 改为获取全部字段，在 _base_map 中按 field_names 提取。
        records = await _search_entity_records_with_fallback(
            db,
            entity_code,
            field_names=None,
        )
        items = [_base_map(r, entity, field_names) for r in records]
        items = [item for item in items if _has_visible_field_value(item, field_names)]
    except Exception as e:
        logger.warning("Feishu list failed for %s: %s", entity_code, e)
        return _build_page_result([], 0, page, page_size)

    if keyword and keyword_fields:
        kw = keyword.lower()
        items = [
            it
            for it in items
            if any(kw in (str(it.get(f) or "")).lower() for f in keyword_fields)
        ]

    # Field-specific filters (exact match)
    if filters:
        for field_key, field_value in filters.items():
            if field_value:
                items = [
                    it for it in items if str(it.get(field_key) or "") == field_value
                ]

    items.sort(key=lambda x: str(x.get(sort_field) or ""), reverse=True)
    start = (page - 1) * page_size
    result = _build_page_result(
        items[start : start + page_size], len(items), page, page_size
    )
    result["fields"] = field_names
    return result


async def _get_feishu_one(
    db: AsyncSession,
    entity_code: str,
    field_names: list[str],
    record_id: str,
) -> dict[str, Any]:
    """Generic Feishu get-one by record_id."""
    _, entity = await _resolve_runtime_entity(db, entity_code, direction="pull")
    records = await _search_entity_records_with_fallback(
        db, entity_code, field_names=field_names
    )
    for r in records:
        if str(r.get("record_id") or "") == record_id:
            return _base_map(r, entity, field_names)
    raise NotFoundException(resource="飞书记录", resource_id=str(record_id))


async def _pull_count(db: AsyncSession, entity_code: str) -> dict[str, int]:
    try:
        _, _entity = await _resolve_runtime_entity(db, entity_code, direction="pull")
    except AppException:
        return {"synced": 0, "failed": 0}
    try:
        records = await _search_entity_records(db, entity_code)
    except Exception:
        return {"synced": 0, "failed": 0}
    return {"synced": len(records), "failed": 0}


# 结果信封里的元字段（不算业务列）
_RESULT_META_KEYS = frozenset({"record_id", "created_at", "updated_at"})


def _map_all_fields(record: dict[str, Any], entity: Any) -> dict[str, Any]:
    """动态映射：以飞书记录的真实字段名为键（不依赖硬编码字段清单）。

    与 _base_map 的差别：字段清单来自记录本身，飞书表增删列后页面自动跟随。
    硬编码清单一旦与真实列名不一致（改名/换表），_has_visible_field_value 会把
    整张表的行都过滤掉，页面表现为"有数据但一条都不显示"。
    """
    fields = record.get("fields") or {}
    modified_at = feishu_sync_service._get_record_modified_at(record)
    created_at = (
        _parse_dt(record.get("created_time")) or modified_at or datetime.now(UTC)
    )
    result: dict[str, Any] = {
        "record_id": str(record.get("record_id") or ""),
        "created_at": _dt_iso(created_at),
        "updated_at": _dt_iso(modified_at or created_at),
    }
    for name in fields:
        key = str(name or "").strip()
        if not key:
            continue
        result[key] = _smart_normalize_value(_field(fields, entity, key))
    return result


def _collect_field_names(items: list[dict[str, Any]]) -> list[str]:
    """按首次出现顺序汇总业务列名（飞书返回顺序即表内列顺序）。"""
    names: list[str] = []
    seen: set[str] = set()
    for item in items:
        for key in item:
            if key in _RESULT_META_KEYS or key in seen:
                continue
            seen.add(key)
            names.append(str(key))
    return names


async def _list_feishu_dynamic(
    db: AsyncSession,
    entity_code: str,
    *,
    keyword: str | None = None,
    filters: dict[str, str] | None = None,
    page: int = 1,
    page_size: int = 20,
    month: str | None = None,
    month_field: str = "生成日期",
) -> dict[str, Any]:
    """镜像未就绪时的实时兜底读取：列完全跟随飞书表真实字段。

    附件列返回 [{name,url,file_token,type,size}]、人员列返回 [{name,avatar_url,id}]、
    超链接返回 {link,text}，与镜像 cells 结构一致，前端渲染逻辑共用一套。
    month 传入时按 month_field 的毫秒时间戳落在当月过滤（与镜像路径同口径）。
    """
    try:
        _, entity = await _resolve_runtime_entity(db, entity_code, direction="pull")
        records = await _search_entity_records_with_fallback(
            db, entity_code, field_names=None
        )
        items = [_map_all_fields(record, entity) for record in records]
    except Exception as e:
        logger.warning("Feishu dynamic list failed for %s: %s", entity_code, e)
        return _build_page_result([], 0, page, page_size)

    field_names = _collect_field_names(items)
    items = [
        item
        for item in items
        if any(_normalize(item.get(name)) for name in field_names)
    ]

    if keyword:
        kw = keyword.lower()
        items = [
            it
            for it in items
            if any(kw in str(it.get(name) or "").lower() for name in field_names)
        ]

    if filters:
        for field_key, field_value in filters.items():
            if field_value:
                items = [
                    it for it in items if str(it.get(field_key) or "") == field_value
                ]

    if month:
        low_ms, high_ms = resolve_month_range_ms(month)

        def _in_month(value: Any) -> bool:
            try:
                return value is not None and low_ms <= float(value) < high_ms
            except (TypeError, ValueError):
                return False

        items = [it for it in items if _in_month(it.get(month_field))]

    items.sort(key=lambda x: str(x.get("updated_at") or ""), reverse=True)
    start = (page - 1) * page_size
    result = _build_page_result(
        items[start : start + page_size], len(items), page, page_size
    )
    result["fields"] = field_names
    return result
