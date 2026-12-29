"""Receive events solely for the reporting bot, independently of the shared app."""

import asyncio
import logging
from collections import OrderedDict
from time import monotonic
from typing import Any

from app.core import feishu_worker
from app.core.database import async_session_factory
from app.platform.integrations.feishu.ws_client import FeishuWsClient

from . import feishu
from .applications import ReportingApp, list_apps
from .repository import ReportingRepository

logger = logging.getLogger(__name__)
_client: FeishuWsClient | None = None


async def is_connected() -> bool:
    if feishu_worker.worker is not None:
        try:
            async with asyncio.timeout(2):
                status = await feishu_worker.worker.call("safety.reporting.status")
                return status.get("connected") is True
        except (RuntimeError, TimeoutError, OSError, ValueError):
            logger.warning("隐患台账机器人连接状态暂不可用")
            return False
    return _client is not None and _client.connected


def make_client(app: ReportingApp) -> FeishuWsClient:
    # Scope the short retry window to this app. The database still guards state
    # transitions across reconnects and process restarts.
    recent: OrderedDict[tuple[str, str], float] = OrderedDict()

    def payload(envelope: dict[str, Any], kind: str) -> dict[str, Any] | None:
        header, event = envelope.get("header"), envelope.get("event")
        if (
            not isinstance(header, dict)
            or header.get("app_id") != app.app_id
            or header.get("event_type") != kind
            or not isinstance(event, dict)
        ):
            return None
        event_id = header.get("event_id")
        if isinstance(event_id, str) and event_id:
            now = monotonic()
            while recent and next(iter(recent.values())) <= now:
                recent.popitem(last=False)
            key = (kind, event_id)
            if key in recent:
                return None
            recent[key] = now + 600
            if len(recent) > 4096:
                recent.popitem(last=False)
        return event

    async def message(kind: str, envelope: dict[str, Any]) -> None:
        if kind != "im.message.receive_v1":
            return
        event = payload(envelope, kind)
        if event is not None:
            try:
                await feishu.on_message(event, app)
            except Exception as exc:
                event_id = envelope["header"].get("event_id")
                if isinstance(event_id, str):
                    recent.pop((kind, event_id), None)
                logger.warning("处理隐患台账机器人消息失败 (%s)", type(exc).__name__)

    async def card(envelope: dict[str, Any]) -> dict[str, Any] | None:
        event = payload(envelope, "card.action.trigger")
        return await feishu.on_card(event, app) if event is not None else None

    return FeishuWsClient(
        name="hazard-reporting",
        card_action_handler=card,
        other_event_dispatcher=message,
        use_feishu_proxy=True,
        keep_reconnecting=True,
    )


async def selected_app() -> ReportingApp | None:
    async with async_session_factory() as db:
        flow = await ReportingRepository(db).config()
        if not flow.apps:
            return None
        return (await list_apps(db)).get(flow.apps[0].app_id)


async def run_reporting() -> None:
    """Keep one connection across edits. Only rotate it on credential changes."""
    global _client
    current: ReportingApp | None = None
    delivery = asyncio.create_task(feishu.deliver_pending())
    try:
        while True:
            try:
                app = await selected_app()
                if app != current or (_client and not _client.running):
                    if _client is not None:
                        await _client.aclose()
                    current = None
                    _client = None
                    if app:
                        _client = make_client(app)
                        _client.start(app.app_id, app.app_secret)
                        current = app
            except Exception as exc:
                logger.warning("刷新隐患台账机器人失败 (%s)", type(exc).__name__)
            await asyncio.sleep(10)
    finally:
        delivery.cancel()
        await asyncio.gather(delivery, return_exceptions=True)
        if _client is not None:
            await _client.aclose()
            _client = None
        if feishu._jobs:
            pending = tuple(feishu._jobs)
            for job in pending:
                job.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
