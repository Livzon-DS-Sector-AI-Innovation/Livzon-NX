"""妙搭作业票只读镜像同步。

原作业票引擎已下线，发起/审批/签字全部由飞书妙搭系统承接。本模块职责：
- 每分钟从妙搭 OpenAPI 全量拉取作业票列表（两轮合并：全部 + 已作废），
  upsert 到 safety.miao_work_permits 只读镜像表；
- 台账详情按需拉取（includeSignature=true，含手写签名 base64），
  带 60 秒缓存；PDF 由妙搭服务端生成，API 层做代理；
- 配置（Base URL / API Key / 开关）来自安全模块设置页，Key 解密后仅进程内使用。

只读原则：不向妙搭写任何数据；本平台不承接任何作业票写操作。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.safety.feishu.runtime_config import (
    SafetyFeishuConfigError,
    decrypt_stored_secret,
)
from app.modules.safety.models import MiaoWorkPermit, SafetyFeishuAppSettings

logger = logging.getLogger(__name__)

MIAO_PAGE_SIZE = 100
MIAO_HTTP_TIMEOUT = 15.0
MIAO_HTTP_ATTEMPTS = 3
DETAIL_CACHE_SECONDS = 60
# 安全模块固定对接的妙搭应用；设置页留空时回退到该地址
DEFAULT_MIAO_API_BASE_URL = (
    "https://j0eukrlohu.feishuapp.com/app/app_17jq1g6gkxz"
)
# 列表默认排除已作废票，需显式再拉一轮 cancelled 才能形成全量镜像
MIAO_STATUS_FILTERS: tuple[str | None, ...] = (None, "cancelled")


class MiaoSyncError(RuntimeError):
    """妙搭接口调用失败（消息已脱敏，不含凭证）。"""


@dataclass(frozen=True)
class MiaoConfig:
    base_url: str
    api_key: str
    sync_enabled: bool


async def load_miao_config(db: AsyncSession) -> MiaoConfig | None:
    """读取妙搭对接配置；未启用/未配置返回 None（同步循环静默跳过）。"""
    result = await db.execute(
        select(SafetyFeishuAppSettings)
        .where(SafetyFeishuAppSettings.is_deleted.is_(False))
        .order_by(SafetyFeishuAppSettings.updated_at.desc())
        .limit(1)
    )
    model = result.scalar_one_or_none()
    if model is None or not model.miao_sync_enabled:
        return None
    base_url = (model.miao_api_base_url or "").strip().rstrip("/")
    if not base_url:
        base_url = DEFAULT_MIAO_API_BASE_URL
    try:
        api_key = decrypt_stored_secret(model.miao_api_key)
    except SafetyFeishuConfigError:
        logger.warning("妙搭 API Key 解密失败（加密密钥已轮换），请在设置页重新保存")
        return None
    if not api_key:
        return None
    return MiaoConfig(base_url=base_url, api_key=api_key, sync_enabled=True)


def _parse_miao_dt(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def _is_uuid(text: str) -> bool:
    try:
        UUID(text)
        return True
    except ValueError:
        return False


async def _get_json(
    client: httpx.AsyncClient,
    url: str,
    *,
    api_key: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """GET JSON（超时/5xx 重试 MIAO_HTTP_ATTEMPTS 次，其余错误立即抛出）。"""
    last_error = ""
    for attempt in range(1, MIAO_HTTP_ATTEMPTS + 1):
        try:
            response = await client.get(
                url,
                params=params,
                headers={"Authorization": f"Bearer {api_key}"},
            )
            if response.status_code in (401, 403):
                raise MiaoSyncError("妙搭 API Key 无效或未授权该路径（HTTP 401/403）")
            if response.status_code >= 500 and attempt < MIAO_HTTP_ATTEMPTS:
                last_error = f"HTTP {response.status_code}"
                continue
            response.raise_for_status()
            payload = response.json()
            return payload if isinstance(payload, dict) else {}
        except httpx.TimeoutException:
            last_error = "请求超时"
            if attempt >= MIAO_HTTP_ATTEMPTS:
                raise MiaoSyncError(f"妙搭接口请求超时（{last_error}）") from None
        except httpx.HTTPStatusError as exc:
            raise MiaoSyncError(
                f"妙搭接口返回 HTTP {exc.response.status_code}"
            ) from None
        except httpx.HTTPError as exc:
            raise MiaoSyncError(
                f"妙搭接口网络错误（{type(exc).__name__}）"
            ) from None
    raise MiaoSyncError(f"妙搭接口连续失败（{last_error}）")


async def _fetch_all_items(
    client: httpx.AsyncClient, config: MiaoConfig, status: str | None
) -> list[dict[str, Any]]:
    """按页拉取列表直至取尽；status=None 表示除已作废外全部。"""
    items: list[dict[str, Any]] = []
    page = 1
    while True:
        params: dict[str, Any] = {"page": page, "pageSize": MIAO_PAGE_SIZE}
        if status:
            params["status"] = status
        payload = await _get_json(
            client,
            f"{config.base_url}/openapi/permits",
            api_key=config.api_key,
            params=params,
        )
        batch = payload.get("items") or []
        if not isinstance(batch, list):
            batch = []
        items.extend(item for item in batch if isinstance(item, dict))
        total = int(payload.get("total") or 0)
        if not batch or len(items) >= total or page * MIAO_PAGE_SIZE >= total:
            break
        page += 1
        if page > 200:  # 防御：异常 total 导致死循环
            logger.warning("妙搭列表翻页超过 200 页，提前结束")
            break
    return items


def _apply_item(row: MiaoWorkPermit, item: dict[str, Any]) -> None:
    row.permit_no = str(item.get("permitNo") or "")[:64]
    row.permit_type = str(item.get("permitType") or "")[:8]
    row.permit_type_label = item.get("permitTypeLabel") or None
    row.status = str(item.get("status") or "")[:16]
    row.status_label = item.get("statusLabel") or None
    row.applicant_unit = item.get("applicantUnit") or None
    row.work_unit = item.get("workUnit") or None
    row.content = item.get("content") or None
    row.location = item.get("location") or None
    row.planned_start = item.get("plannedStart") or ""
    row.planned_end = item.get("plannedEnd") or ""
    row.created_at_miao = _parse_miao_dt(item.get("createdAt"))
    row.created_by_miao = (
        str(item["createdBy"])[:64] if item.get("createdBy") else None
    )
    row.applicant_name = item.get("applicantName") or None
    current_step = item.get("currentStep")
    row.current_step = int(current_step) if isinstance(current_step, int) else None
    steps = item.get("steps")
    row.steps = steps if isinstance(steps, list) else []
    row.last_seen_at = datetime.now(UTC)


async def _upsert_items(db: AsyncSession, items: list[dict[str, Any]]) -> int:
    """按妙搭 UUID upsert 镜像行；软删行遇到即恢复。返回写入条数。"""
    now = datetime.now(UTC)
    parsed: dict[UUID, dict[str, Any]] = {}
    for item in items:
        raw_id = str(item.get("id") or "")
        if not _is_uuid(raw_id):
            continue
        parsed[UUID(raw_id)] = item
    if not parsed:
        return 0
    existing_rows = (
        (
            await db.execute(
                select(MiaoWorkPermit).where(MiaoWorkPermit.id.in_(parsed))
            )
        )
        .scalars()
        .all()
    )
    existing = {row.id: row for row in existing_rows}
    for permit_id, item in parsed.items():
        row = existing.get(permit_id)
        if row is None:
            row = MiaoWorkPermit(id=permit_id)
            db.add(row)
        elif row.is_deleted:
            row.is_deleted = False
        _apply_item(row, item)
        row.last_seen_at = now
    await db.flush()
    return len(parsed)


async def _soft_delete_missing(db: AsyncSession, seen: set[UUID]) -> int:
    rows = (
        (
            await db.execute(
                select(MiaoWorkPermit).where(MiaoWorkPermit.is_deleted.is_(False))
            )
        )
        .scalars()
        .all()
    )
    removed = 0
    for row in rows:
        if row.id in seen:
            continue
        row.is_deleted = True
        removed += 1
    if removed:
        await db.flush()
    return removed


async def _record_sync_status(
    db: AsyncSession, *, status: str, error: str | None = None
) -> None:
    result = await db.execute(
        select(SafetyFeishuAppSettings)
        .where(SafetyFeishuAppSettings.is_deleted.is_(False))
        .order_by(SafetyFeishuAppSettings.updated_at.desc())
        .limit(1)
    )
    model = result.scalar_one_or_none()
    if model is None:
        return
    model.miao_last_sync_at = datetime.now(UTC)
    model.miao_last_sync_status = status
    model.miao_last_sync_error = (error or "")[:2000] or None


async def sync_miao_permits(db: AsyncSession) -> dict[str, Any]:
    """执行一次全量镜像同步。

    返回 {"status": "ok"/"skipped"/"error", "synced": n, "removed": n,
    "error": str|None}。两轮全部成功才软删消失行（防接口抖动误删）。
    """
    config = await load_miao_config(db)
    if config is None:
        return {"status": "skipped", "synced": 0, "removed": 0, "error": None}
    try:
        async with httpx.AsyncClient(timeout=MIAO_HTTP_TIMEOUT) as client:
            merged: list[dict[str, Any]] = []
            for status_filter in MIAO_STATUS_FILTERS:
                merged.extend(await _fetch_all_items(client, config, status_filter))
        synced = await _upsert_items(db, merged)
        seen = {
            UUID(str(item.get("id")))
            for item in merged
            if item.get("id") and _is_uuid(str(item.get("id")))
        }
        removed = await _soft_delete_missing(db, seen)
        await _record_sync_status(db, status="ok")
        await db.commit()
        return {"status": "ok", "synced": synced, "removed": removed, "error": None}
    except MiaoSyncError as exc:
        await db.rollback()
        await _record_sync_status(db, status="error", error=str(exc))
        await db.commit()
        logger.warning("妙搭作业票同步失败: %s", exc)
        return {"status": "error", "synced": 0, "removed": 0, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - 同步循环不可因单轮异常退出
        await db.rollback()
        message = f"{type(exc).__name__}: {str(exc)[:300]}"
        try:
            await _record_sync_status(db, status="error", error=message)
            await db.commit()
        except Exception:  # noqa: BLE001
            await db.rollback()
        logger.exception("妙搭作业票同步异常")
        return {"status": "error", "synced": 0, "removed": 0, "error": message}


async def fetch_miao_detail(
    db: AsyncSession, permit_id: UUID, *, force: bool = False
) -> dict[str, Any] | None:
    """台账详情：优先返回 60 秒内缓存；过期或缺失时实时拉取（含签名图）。

    妙搭接口失败时回退旧缓存（仍可用，签名图可能略旧）。
    """
    result = await db.execute(
        select(MiaoWorkPermit).where(
            MiaoWorkPermit.id == permit_id,
            MiaoWorkPermit.is_deleted.is_(False),
        )
    )
    row = result.scalar_one_or_none()
    if row is None:
        return None
    fresh = (
        row.detail is not None
        and row.detail_fetched_at is not None
        and datetime.now(UTC) - row.detail_fetched_at
        < timedelta(seconds=DETAIL_CACHE_SECONDS)
    )
    if fresh and not force:
        return dict(row.detail or {})
    config = await load_miao_config(db)
    if config is None:
        return dict(row.detail or {}) if row.detail else None
    try:
        async with httpx.AsyncClient(timeout=MIAO_HTTP_TIMEOUT) as client:
            payload = await _get_json(
                client,
                f"{config.base_url}/openapi/permits/{permit_id}",
                api_key=config.api_key,
                # rendered 整票全文（条文原文/勾选态/签字人）目前默认返回，
                # 显式传防妙搭日后改默认值
                params={"includeSignature": "true", "includeContent": "true"},
            )
    except MiaoSyncError as exc:
        logger.warning("妙搭详情拉取失败，回退缓存: %s", exc)
        return dict(row.detail or {}) if row.detail else None
    row.detail = payload
    row.detail_fetched_at = datetime.now(UTC)
    await db.commit()
    return payload


__all__ = [
    "DEFAULT_MIAO_API_BASE_URL",
    "DETAIL_CACHE_SECONDS",
    "MiaoConfig",
    "MiaoSyncError",
    "fetch_miao_detail",
    "load_miao_config",
    "sync_miao_permits",
]
