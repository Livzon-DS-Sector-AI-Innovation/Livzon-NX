"""Read the Feishu source for CAPA plans using the local ownership boundary."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException, ForbiddenException, NotFoundException
from app.modules.quality import repository
from app.modules.quality.page_access import quality_record_page_scope
from app.modules.quality.service.quality_common import _build_page_result
from app.modules.quality.service.quality_feishu_sync import (
    QualityFeishuEntityRuntimeConfig,
    QualityFeishuRuntimeConfig,
    _require_table_id,
    feishu_sync,
)
from app.platform.identity.data_scope import DepartmentScope
from app.platform.integrations.feishu.bitable import BitableClient

# ──────────────────────────────────────────────
#  Field-name constants (centralized Chinese field names)
# ──────────────────────────────────────────────


class CapaPlanTrackFields:
    """CAPA 计划跟踪飞书表中文字段名常量。"""

    COMPLETE_TIME = "完成时间"
    OWNER = "责任人"
    DEPT_OWNER = "部门负责人"
    RELATED_CAPA_CODE = "关联CAPA编号"
    OWNER_CONFIRMED = "责任人确认"
    DEPT_OWNER_CONFIRMED = "部门负责人确认"


# ──────────────────────────────────────────────
#  Field types used by the source response
# ──────────────────────────────────────────────
_CAPA_PLAN_DATETIME_FIELDS = {
    CapaPlanTrackFields.COMPLETE_TIME,
}
_CAPA_PLAN_USER_FIELDS = {
    CapaPlanTrackFields.OWNER,
}
_CAPA_PLAN_READONLY_FIELDS = {
    CapaPlanTrackFields.DEPT_OWNER,
    CapaPlanTrackFields.RELATED_CAPA_CODE,
    CapaPlanTrackFields.OWNER_CONFIRMED,
    CapaPlanTrackFields.DEPT_OWNER_CONFIRMED,
}
_CAPA_PLAN_CHECKBOX_FIELDS = {
    CapaPlanTrackFields.OWNER_CONFIRMED,
    CapaPlanTrackFields.DEPT_OWNER_CONFIRMED,
}

# ──────────────────────────────────────────────
#  Parse helpers  (Feishu raw -> Python dict)
# ──────────────────────────────────────────────


def _parse_date_field(value: Any) -> str | None:
    """Millisecond timestamp (int) -> YYYY‑MM‑DD string."""
    if value in (None, "", []):
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value) / 1000, tz=UTC).strftime("%Y-%m-%d")
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        if stripped.isdigit():
            return datetime.fromtimestamp(int(stripped) / 1000, tz=UTC).strftime(
                "%Y-%m-%d"
            )
    return str(value)


def _parse_user_field(value: Any) -> str | None:
    """Feishu User list -> display name."""
    if not value:
        return None
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                name = item.get("name")
                if name:
                    return str(name)
        if value:
            first = value[0]
            if isinstance(first, dict):
                return str(first.get("id") or "")
            return str(first)
        return None
    if isinstance(value, dict):
        return str(value.get("name") or value.get("id") or "")
    return str(value)


def _parse_checkbox_field(value: Any) -> bool:
    """Checkbox field -> bool."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "是", "已确认"}
    return bool(value)


def _parse_text_field(value: Any) -> str | None:
    """Extract plain text from Feishu text/rich-text field (may be array of objects)."""
    if value in (None, "", []):
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, dict):
                text = item.get("text")
                if text:
                    parts.append(str(text))
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(parts) if parts else None
    if isinstance(value, dict):
        return str(value.get("text") or "")
    return str(value)


# ──────────────────────────────────────────────
#  Record‑level parse helpers
# ──────────────────────────────────────────────


def _parse_capa_plan_track_fields(fields: dict[str, Any]) -> dict[str, Any]:
    """Convert a raw CAPA plan track Feishu fields dict into a clean Python dict."""
    result: dict[str, Any] = {}
    for key, value in fields.items():
        if key in _CAPA_PLAN_DATETIME_FIELDS:
            result[key] = _parse_date_field(value)
        elif key in _CAPA_PLAN_USER_FIELDS:
            result[key] = _parse_user_field(value)
        elif key in _CAPA_PLAN_CHECKBOX_FIELDS:
            result[key] = _parse_checkbox_field(value)
        elif key in _CAPA_PLAN_READONLY_FIELDS:
            continue
        else:
            result[key] = _parse_text_field(value)
    return result


def _plan_item(record: dict[str, Any], record_id: str) -> dict[str, Any]:
    item = _parse_capa_plan_track_fields(record.get("fields") or {})
    item["record_id"] = record_id
    item["created_time"] = record.get("created_time")
    item["last_modified_time"] = record.get("last_modified_time")
    return item


async def _plan_read_scope(db: AsyncSession) -> DepartmentScope:
    scope = await quality_record_page_scope(db)
    if scope is None:
        raise ForbiddenException(message="读取飞书CAPA计划跟踪需要可信页面授权")
    return scope


async def _resolve_entity(
    db: AsyncSession,
    entity_code: str,
    direction: str,
) -> tuple[QualityFeishuRuntimeConfig, QualityFeishuEntityRuntimeConfig]:
    runtime = await feishu_sync._resolve_runtime(db)
    entity = runtime.get_entity_config(entity_code, direction=direction)
    if (
        not runtime.is_enabled()
        or not entity
        or not entity.app_token
        or not entity.table_id
    ):
        raise AppException(status_code=400, message=f"{entity_code} 飞书 Base 未启用")
    return runtime, entity


def _make_client(
    runtime: QualityFeishuRuntimeConfig,
    entity: QualityFeishuEntityRuntimeConfig,
) -> BitableClient:
    return BitableClient(
        app_token=entity.app_token,
        app_id=runtime.app_id,
        app_secret=runtime.app_secret,
    )


def _contains_keyword(item: dict[str, Any], keyword: str | None) -> bool:
    if not keyword:
        return True
    kw = keyword.lower()
    for field_value in item.values():
        if field_value is None:
            continue
        if isinstance(field_value, str) and kw in field_value.lower():
            return True
    return False


# ══════════════════════════════════════════════
#  飞书 CAPA 计划跟踪查询
# ══════════════════════════════════════════════


async def list_capa_plan_tracks(
    db: AsyncSession,
    keyword: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    """获取飞书CAPA计划跟踪记录列表，支持关键词过滤与分页。

    Args:
        db: 异步数据库会话，用于解析飞书运行时配置。
        keyword: 关键词，在所有字段值中做大小写不敏感包含匹配；``None`` 表示不过滤。
        page: 页码，从 1 开始。
        page_size: 每页条数。

    Returns:
        分页结果字典，包含 ``items``、``total``、``page``、``page_size`` 四个键。
    """
    scope = await _plan_read_scope(db)
    runtime, entity = await _resolve_entity(db, "capa_plan_track", direction="pull")
    table_id = _require_table_id(entity)
    client = _make_client(runtime, entity)
    records = await client.search_records(
        table_id,
        automatic_fields=True,
        page_size=500,
        user_id_type="union_id",
    )
    identified = [
        (record_id, record)
        for record in records
        if isinstance(record_id := record.get("record_id"), str) and record_id
    ]
    visible_ids = await repository.visible_capa_plan_feishu_ids(
        db, {record_id for record_id, _ in identified}, table_id, scope
    )
    items = [
        _plan_item(record, record_id)
        for record_id, record in identified
        if record_id in visible_ids
    ]

    if keyword:
        items = [item for item in items if _contains_keyword(item, keyword)]

    items.sort(
        key=lambda item: (
            item.get("last_modified_time") or item.get("created_time") or ""
        ),
        reverse=True,
    )
    start = (page - 1) * page_size
    end = start + page_size
    return _build_page_result(items[start:end], len(items), page, page_size)


async def get_capa_plan_track_record(
    db: AsyncSession,
    record_id: str,
) -> dict[str, Any]:
    """根据记录 ID 获取单条飞书CAPA计划跟踪详情。

    Args:
        db: 异步数据库会话，用于解析飞书运行时配置。
        record_id: 飞书 bitable 记录 ID。

    Returns:
        解析后的计划跟踪字段字典，包含 ``record_id``、``created_time``、
        ``last_modified_time`` 等元数据。

    Raises:
        NotFoundException: 记录不存在时抛出。
    """
    scope = await _plan_read_scope(db)
    runtime, entity = await _resolve_entity(db, "capa_plan_track", direction="pull")
    table_id = _require_table_id(entity)
    visible_ids = await repository.visible_capa_plan_feishu_ids(
        db, {record_id}, table_id, scope
    )
    if record_id not in visible_ids:
        raise ForbiddenException(message="飞书CAPA计划跟踪不在当前页面可见范围内")
    client = _make_client(runtime, entity)
    record = await client.get_record(table_id, record_id, user_id_type="union_id")
    if not record:
        raise NotFoundException("飞书CAPA计划跟踪记录", record_id)
    if record.get("record_id") not in (None, "", record_id):
        raise AppException(status_code=502, message="飞书返回的CAPA计划标识与请求不符")
    return _plan_item(record, record_id)
