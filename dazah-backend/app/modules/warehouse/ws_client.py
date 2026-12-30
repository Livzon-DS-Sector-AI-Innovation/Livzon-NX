"""Warehouse Feishu WebSocket lifecycle."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from app.core import feishu_worker
from app.core.database import async_session_factory
from app.modules.warehouse.schemas import WarehouseFeishuWsStatus
from app.platform.integrations.feishu.bitable_sync_client import BitableSyncClient
from app.platform.integrations.feishu.ws_client import stop_ws_client

if TYPE_CHECKING:
    import lark_oapi as lark  # type: ignore[import-untyped]
    from lark_oapi.api.drive.v1 import (  # type: ignore[import-untyped]
        P2DriveFileBitableRecordChangedV1,
    )

logger = logging.getLogger(__name__)

_WS_NAME = "warehouse-feishu-ws"
_main_loop: asyncio.AbstractEventLoop | None = None
_card_ws: Any = None
_enabled = False
_connected = False
_app_id: str | None = None
_app_tokens: dict[str, str] = {}
_last_started_at: datetime | None = None
_last_error: str | None = None


def set_main_loop(loop: asyncio.AbstractEventLoop) -> None:
    global _main_loop
    _main_loop = loop


def _build_event_handler() -> lark.EventDispatcherHandler:
    import lark_oapi as lark

    return (
        lark.EventDispatcherHandler.builder("", "")
        .register_p2_drive_file_bitable_record_changed_v1(_on_bitable_record_changed)
        .build()
    )


def _on_bitable_record_changed(data: P2DriveFileBitableRecordChangedV1) -> None:
    event = data.event
    if not event:
        return
    actions = [
        {
            "record_id": action.record_id,
            "action": action.action,
        }
        for action in (event.action_list or [])
    ]
    if _main_loop is None:
        logger.error("仓储飞书 WS 主 event loop 未设置")
        return
    future = asyncio.run_coroutine_threadsafe(
        _handle_bitable_record_changed(
            file_token=event.file_token or "",
            table_id=event.table_id or "",
            revision=event.revision,
            update_time=event.update_time,
            actions=actions,
        ),
        _main_loop,
    )
    try:
        future.result(timeout=120)
    except Exception:
        logger.exception("仓储飞书多维表事件异步处理失败")


def _as_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


async def _dispatch_ws_event(event_type: str, envelope: dict[str, Any]) -> None:
    if event_type != "drive.file.bitable_record_changed_v1":
        return
    event = envelope.get("event")
    if not isinstance(event, dict):
        return
    actions = [
        {
            "record_id": action.get("record_id"),
            "action": action.get("action"),
        }
        for action in (event.get("action_list") or [])
        if isinstance(action, dict)
    ]
    await _handle_bitable_record_changed(
        file_token=str(event.get("file_token") or ""),
        table_id=str(event.get("table_id") or ""),
        revision=_as_int(event.get("revision")),
        update_time=_as_int(event.get("update_time")),
        actions=actions,
    )


async def _handle_card_action(envelope: dict[str, Any]) -> dict[str, Any] | None:
    from app.modules.warehouse.liquid_weigh import handle_liquid_weigh_card_action
    from app.modules.warehouse.solid_inbound import handle_solid_inbound_card_action

    result = await handle_liquid_weigh_card_action(envelope)
    if result is not None:
        return result
    return await handle_solid_inbound_card_action(envelope)


async def _handle_bitable_record_changed(
    *,
    file_token: str,
    table_id: str,
    revision: int | None,
    update_time: int | None,
    actions: list[dict[str, str | None]],
) -> None:
    from app.modules.warehouse.service import WarehouseService

    async with async_session_factory() as session:
        service = WarehouseService(session)
        result = await service.handle_feishu_bitable_record_changed(
            file_token=file_token,
            table_id=table_id,
            revision=revision,
            update_time=update_time,
            actions=actions,
        )
        if result.get("matched"):
            logger.info(
                "仓储飞书 WS 事件已处理: table=%s status=%s",
                result.get("table_kind"),
                result.get("status"),
            )


async def start_ws_from_db() -> WarehouseFeishuWsStatus:
    global _last_error
    if _main_loop is None:
        set_main_loop(asyncio.get_running_loop())

    try:
        from app.core.secrets import decrypt_secret
        from app.modules.warehouse.repository import WarehouseRepository

        async with async_session_factory() as session:
            repo = WarehouseRepository(session)
            config = await repo.get_active_feishu_config()
            # 订阅范围只认仓储设置页维护的页面绑定（DB），换 Base 后新表照常订阅
            page_configs = await repo.list_page_feishu_configs()
        app_id = config.app_id if config else ""
        app_secret = (
            decrypt_secret(config.encrypted_app_secret)
            if config and config.encrypted_app_secret
            else ""
        )
        page_tokens: list[str] = []
        for item in page_configs:
            token = item.get("app_token")
            if isinstance(token, str) and token:
                page_tokens.append(token)
        app_tokens = {
            f"source_{index + 1}": token
            for index, token in enumerate(dict.fromkeys(page_tokens))
        }
        if not app_id or not app_secret or not app_tokens:
            await stop_ws()
            _last_error = "未配置独立仓储飞书应用或仓储数据入口"
            return await get_ws_status()
        return await restart_ws_with_config(
            app_id=app_id,
            app_secret=app_secret,
            app_tokens=app_tokens,
        )
    except Exception as exc:
        await stop_ws()
        _last_error = f"读取仓储飞书配置失败：{type(exc).__name__}"
        logger.warning(_last_error)
        return await get_ws_status()


async def restart_ws_from_db() -> WarehouseFeishuWsStatus:
    if feishu_worker.worker is not None:
        result = await feishu_worker.worker.call("warehouse.restart")
        return WarehouseFeishuWsStatus.model_validate(result)
    return await start_ws_from_db()


async def restart_ws_with_config(
    *,
    app_id: str,
    app_secret: str,
    app_tokens: dict[str, str],
) -> WarehouseFeishuWsStatus:
    global _app_id, _app_tokens, _connected, _enabled, _last_error, _last_started_at
    if _main_loop is None:
        set_main_loop(asyncio.get_running_loop())

    global _card_ws
    stop_ws_client(_WS_NAME)
    if _card_ws is not None:
        _card_ws.stop()
        _card_ws = None
    _enabled = bool(app_id and app_secret and app_tokens)
    _connected = False
    _app_id = app_id or None
    _app_tokens = dict(app_tokens)
    _last_error = None

    if not _enabled:
        _last_error = "App ID、App Secret 或已发现的数据入口未配置"
        return await get_ws_status()

    try:
        for app_token in app_tokens.values():
            client = BitableSyncClient(
                app_id=app_id,
                app_secret=app_secret,
                app_token=app_token,
            )
            await client.subscribe_bitable()
        from app.platform.integrations.feishu.ws_client import FeishuWsClient

        _card_ws = FeishuWsClient(
            name=_WS_NAME,
            card_action_handler=_handle_card_action,
            other_event_dispatcher=_dispatch_ws_event,
            keep_reconnecting=True,
            use_feishu_proxy=True,
        )
        _card_ws.start(app_id, app_secret)
        _connected = True
        _last_started_at = datetime.now(UTC)
    except Exception as exc:
        _connected = False
        _last_error = str(exc)
        logger.exception("仓储飞书 WS 启动失败")
    return await get_ws_status()


async def stop_ws() -> None:
    if feishu_worker.worker is not None:
        await feishu_worker.worker.call("warehouse.stop")
        return None
    global _app_tokens, _connected, _enabled, _card_ws
    stop_ws_client(_WS_NAME)
    if _card_ws is not None:
        _card_ws.stop()
        _card_ws = None
    _connected = False
    _enabled = False
    _app_tokens = {}


async def get_ws_status() -> WarehouseFeishuWsStatus:
    if feishu_worker.worker is not None:
        result = await feishu_worker.worker.call("warehouse.status")
        return WarehouseFeishuWsStatus.model_validate(result)
    return WarehouseFeishuWsStatus(
        enabled=_enabled,
        connected=_connected,
        app_id=_app_id,
        app_tokens=_app_tokens,
        last_started_at=_last_started_at,
        last_error=_last_error,
    )
