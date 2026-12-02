"""Production Feishu connections and source-scoped change notifications."""

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select

from app.core.database import async_session_factory
from app.core.secrets import decrypt_secret
from app.modules.production.feishu_sync_events import (
    event_sync_configs,
    record_feishu_change,
)
from app.modules.production.production_feishu_client import ProductionFeishuClient
from app.modules.production.production_feishu_models import ProductionFeishuConfig
from app.platform.integrations.feishu.ws_client import FeishuWsClient

logger = logging.getLogger(__name__)

_RECORD_CHANGED = "drive.file.bitable_record_changed_v1"
_lifecycle_lock = asyncio.Lock()
_enabled = False
_last_error: str | None = None


@dataclass
class _AppSources:
    secret: str = field(repr=False)
    bases: set[str] = field(default_factory=set, repr=False)


class _AppListener:
    def __init__(self, app_id: str, bases: set[str]) -> None:
        self.app_id = app_id
        self._bases = bases
        self._closing = False
        self.connection = FeishuWsClient(
            name="production-feishu-ws",
            other_event_dispatcher=self.dispatch,
            keep_reconnecting=True,
            acknowledge_after_dispatch=True,
        )

    async def dispatch(self, event_type: str, envelope: dict[str, Any]) -> None:
        if self._closing or event_type != _RECORD_CHANGED:
            return
        header, event = envelope.get("header"), envelope.get("event")
        if not isinstance(header, dict) or not isinstance(event, dict):
            return
        if header.get("app_id") not in (None, self.app_id):
            return
        base, table = event.get("file_token"), event.get("table_id")
        if not isinstance(base, str) or not isinstance(table, str) or not table:
            return
        if base not in self._bases:
            return
        event_id = header.get("event_id")
        async with async_session_factory() as session:
            await record_feishu_change(
                session,
                self.app_id,
                base,
                table,
                event_id if isinstance(event_id, str) else None,
            )
            await session.commit()

    async def close(self) -> None:
        self._closing = True
        await self.connection.aclose()


_listeners: list[_AppListener] = []


def _group_sources(
    configs: list[ProductionFeishuConfig],
) -> tuple[dict[str, _AppSources], int]:
    grouped: dict[str, _AppSources] = {}
    conflicting_apps: set[str] = set()
    failures = 0
    for config in configs:
        if config.app_id in conflicting_apps:
            continue
        try:
            secret = decrypt_secret(config.encrypted_app_secret)
        except Exception as exc:
            logger.warning("生产飞书配置解密失败：%s", type(exc).__name__)
            failures += 1
            continue
        if not secret:
            failures += 1
            continue
        group = grouped.setdefault(config.app_id, _AppSources(secret))
        if group.secret != secret:
            conflicting_apps.add(config.app_id)
            del grouped[config.app_id]
            failures += 1
            continue
        group.bases.add(config.bitable_app_token)
    return grouped, failures


async def _close_listeners() -> None:
    results = await asyncio.gather(
        *(listener.close() for listener in _listeners), return_exceptions=True
    )
    for result in results:
        if isinstance(result, BaseException):
            logger.warning("生产飞书长连接关闭失败：%s", type(result).__name__)
    _listeners.clear()


async def start_ws_from_db() -> dict[str, Any]:
    global _enabled, _last_error
    async with _lifecycle_lock:
        await _close_listeners()
        _enabled = False
        _last_error = None
        try:
            async with async_session_factory() as session:
                configs = list(
                    (
                        await session.scalars(
                            select(ProductionFeishuConfig).where(*event_sync_configs())
                        )
                    ).all()
                )
            if not configs:
                _last_error = "未启用生产飞书多维表格配置"
                return await get_ws_status()
            _enabled = True
            groups, config_errors = _group_sources(configs)
            subscription_errors = 0
            for app_id, group in groups.items():
                subscribed = set()
                for base in sorted(group.bases):
                    try:
                        client = ProductionFeishuClient(app_id, group.secret, base)
                        await client.subscribe()
                    except Exception as exc:
                        subscription_errors += 1
                        logger.warning("生产飞书 Base 订阅失败：%s", type(exc).__name__)
                    else:
                        subscribed.add(base)
                if subscribed:
                    listener = _AppListener(app_id, subscribed)
                    listener.connection.start(app_id, group.secret)
                    _listeners.append(listener)
            if config_errors or subscription_errors:
                _last_error = (
                    f"飞书配置异常 {config_errors} 项，"
                    f"Base 订阅失败 {subscription_errors} 项"
                )
        except Exception as exc:
            _last_error = f"生产飞书长连接启动失败：{type(exc).__name__}"
            logger.warning(_last_error)
        return await get_ws_status()


restart_ws_from_db = start_ws_from_db


async def stop_ws() -> None:
    global _enabled, _last_error
    async with _lifecycle_lock:
        await _close_listeners()
        _enabled = False
        _last_error = None


async def get_ws_status() -> dict[str, Any]:
    error = _last_error
    if error is None and any(not item.connection.running for item in _listeners):
        error = "生产飞书长连接已停止重连"
    if error is None:
        retrying = sum(item.connection.last_error is not None for item in _listeners)
        if retrying:
            error = f"{retrying} 个生产飞书应用正在重连"
    return {
        "connected": any(item.connection.connected for item in _listeners),
        "enabled": _enabled,
        "last_error": error,
    }
