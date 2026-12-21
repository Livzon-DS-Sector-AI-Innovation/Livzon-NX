"""Production Feishu connections and source-scoped change notifications."""

import asyncio
import hashlib
import logging
import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import async_session_factory
from app.core.secrets import decrypt_secret
from app.modules.production.feishu_sync_events import (
    event_sync_configs,
    record_feishu_change,
)
from app.modules.production.ipc_photo_config import read_ipc_photo_feishu_config
from app.modules.production.ipc_photo_feishu import IpcPhotoFeishuIntake
from app.modules.production.production_feishu_client import ProductionFeishuClient
from app.modules.production.production_feishu_models import ProductionFeishuConfig
from app.platform.integrations.feishu.ws_client import FeishuWsClient

logger = logging.getLogger(__name__)

_RECORD_CHANGED = "drive.file.bitable_record_changed_v1"
_MESSAGE_RECEIVED = "im.message.receive_v1"
_lifecycle_lock = asyncio.Lock()
_enabled = False
_last_error: str | None = None
_shared_photo_intake: IpcPhotoFeishuIntake | None = None


@dataclass
class _AppSources:
    secret: str = field(repr=False)
    bases: set[str] = field(default_factory=set, repr=False)


class _AppListener:
    def __init__(
        self,
        app_id: str,
        bases: set[str],
        photo_intake: IpcPhotoFeishuIntake | None = None,
    ) -> None:
        self.app_id = app_id
        self._bases = bases
        self._closing = False
        self._photo_intake = photo_intake
        self.connection = FeishuWsClient(
            name="production-feishu-ws",
            card_action_handler=self.card_action,
            other_event_dispatcher=self.dispatch,
            keep_reconnecting=True,
            acknowledge_after_dispatch=True,
        )

    async def card_action(self, envelope: dict[str, Any]) -> dict[str, Any] | None:
        from app.modules.production.yield_cards import handle_callback

        if self._closing:
            return None
        return await handle_callback(self.app_id, envelope)

    async def dispatch(self, event_type: str, envelope: dict[str, Any]) -> None:
        if self._closing:
            return
        header, event = envelope.get("header"), envelope.get("event")
        if not isinstance(header, dict) or not isinstance(event, dict):
            return
        if header.get("app_id") not in (None, self.app_id):
            return
        if event_type == _MESSAGE_RECEIVED:
            if self._photo_intake is not None and header.get("app_id") == self.app_id:
                self._photo_intake.enqueue(event)
            return
        if event_type != _RECORD_CHANGED:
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
        if self._photo_intake is not None:
            await self._photo_intake.close()


_listeners: list[_AppListener] = []
_yield_listeners: dict[str, tuple[bytes, _AppListener]] = {}


def yield_connected(app_id: str) -> bool:
    return any(
        listener.app_id == app_id and listener.connection.connected
        for listener in _listeners
    ) or bool(
        app_id in _yield_listeners and _yield_listeners[app_id][1].connection.connected
    )


async def ensure_yield_listener(app_id: str, secret: str) -> bool:
    """同一生产应用只建一条长连接，避免表格监听器分走卡片回调。"""
    async with _lifecycle_lock:
        existing = next((item for item in _listeners if item.app_id == app_id), None)
        if existing:
            return existing.connection.connected
        fingerprint = hashlib.sha256(secret.encode()).digest()
        current = _yield_listeners.get(app_id)
        if current:
            previous, listener = current
            if previous == fingerprint and listener.connection.running:
                return listener.connection.connected
            await listener.close()
        listener = _AppListener(app_id, set())
        listener.connection.start(app_id, secret)
        _yield_listeners[app_id] = (fingerprint, listener)
        return listener.connection.connected


async def prune_yield_listeners(active: set[str]) -> None:
    async with _lifecycle_lock:
        for app_id in _yield_listeners.keys() - active:
            await _yield_listeners.pop(app_id)[1].close()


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


def route_shared_photo_message(payload: dict[str, Any]) -> bool:
    intake = _shared_photo_intake
    return intake is not None and intake.route_message(payload)


async def _close_listeners() -> None:
    global _shared_photo_intake
    for _, listener in _yield_listeners.values():
        await listener.close()
    _yield_listeners.clear()
    intake = _shared_photo_intake
    _shared_photo_intake = None
    if intake is not None:
        await intake.close()
    results = await asyncio.gather(
        *(listener.close() for listener in _listeners), return_exceptions=True
    )
    for result in results:
        if isinstance(result, BaseException):
            logger.warning("生产飞书长连接关闭失败：%s", type(result).__name__)
    _listeners.clear()


async def _excluded_yield_apps() -> set[str]:
    """本地数据库可能来自备份，避免借同一应用的表格连接接走正式群回调。"""
    from app.core.models import ModuleSetting
    from app.modules.production.yield_group import PREFIX, GroupState

    settings = get_settings()
    if getattr(settings, "APP_ENV", "") != "development":
        return set()
    async with async_session_factory() as session:
        rows = await session.scalars(
            select(ModuleSetting.value).where(
                ModuleSetting.module == "production",
                ModuleSetting.key.startswith(PREFIX, autoescape=True),
                ModuleSetting.is_deleted.is_(False),
            )
        )
        states = [GroupState.model_validate_json(value) for value in rows]
    return {
        s.app.app_id
        for s in states
        if s.app and s.app.app_id != settings.YIELD_TEST_APP_ID
    }


async def start_ws_from_db() -> dict[str, Any]:
    global _enabled, _last_error, _shared_photo_intake
    async with _lifecycle_lock:
        await _close_listeners()
        _enabled = False
        _last_error = None
        try:
            settings = get_settings()
            config = ProductionFeishuConfig
            async with async_session_factory() as session:
                photo = await read_ipc_photo_feishu_config(session)
                chat_id = photo.chat_id
                photo_app_id = photo.app_id
                photo_app_secret = photo.app_secret
                has_photo_credentials = bool(photo_app_id or photo_app_secret)
                if photo.shares_equipment_connection(settings):
                    _shared_photo_intake = IpcPhotoFeishuIntake(
                        photo_app_id, photo_app_secret, chat_id
                    )
                    logger.info("质控照片使用设备飞书长连接")
                    chat_id = ""
                configs = list(
                    (
                        await session.scalars(
                            select(ProductionFeishuConfig).where(*event_sync_configs())
                        )
                    ).all()
                )
                photo_configs = []
                if chat_id and not has_photo_credentials:
                    photo_configs = list(
                        await session.scalars(
                            select(config).where(
                                config.is_active.is_(True),
                                config.is_deleted.is_(False),
                                config.app_id != "",
                                config.encrypted_app_secret != "",
                            )
                        )
                    )
            if not configs and not chat_id:
                _last_error = "未启用生产飞书多维表格配置"
                return await get_ws_status()
            _enabled = True
            groups, config_errors = _group_sources(configs)
            intake_app = None
            intake_group = None
            photo_error = None
            if chat_id:
                if not re.fullmatch(r"oc_[A-Za-z0-9]+", chat_id):
                    photo_error = "质控照片群 ID 或生产飞书应用配置无法唯一确认"
                elif has_photo_credentials:
                    if photo_app_id and photo_app_secret:
                        intake_app = photo_app_id
                        intake_group = _AppSources(photo_app_secret)
                    else:
                        photo_error = "质控照片飞书应用 ID 和密钥需要同时配置"
                else:
                    photo_apps, photo_config_errors = _group_sources(photo_configs)
                    if len(photo_apps) == 1 and not photo_config_errors:
                        intake_app, intake_group = next(iter(photo_apps.items()))
                    else:
                        photo_error = "质控照片群 ID 或生产飞书应用配置无法唯一确认"
                if intake_app is not None and intake_group is not None:
                    group = groups.setdefault(
                        intake_app, _AppSources(intake_group.secret)
                    )
                    if group.secret != intake_group.secret:
                        photo_error = "质控照片飞书应用与生产表格应用的密钥不一致"
                        intake_app = None
            subscription_errors = 0
            excluded = await _excluded_yield_apps() if groups else set()
            for app_id, group in groups.items():
                if app_id in excluded:
                    logger.warning("开发环境已隔离非测试填报应用的生产长连接")
                    continue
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
                intake = None
                if app_id == intake_app:
                    intake = IpcPhotoFeishuIntake(app_id, group.secret, chat_id)
                if subscribed or intake:
                    listener = _AppListener(app_id, subscribed, intake)
                    listener.connection.start(app_id, group.secret)
                    _listeners.append(listener)
            _last_error = photo_error
            if config_errors or subscription_errors:
                _last_error = (
                    f"飞书配置异常 {config_errors} 项，"
                    f"Base 订阅失败 {subscription_errors} 项"
                )
                if photo_error:
                    _last_error = f"{_last_error}，{photo_error}"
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
