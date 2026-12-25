"""Wake and periodically scan the native energy ledger's durable card queue."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any, Protocol, cast

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import async_session_factory, engine
from app.core.exceptions import AppException
from app.core.maintenance import MaintenanceActiveError, business_activity
from app.core.secrets import decrypt_secret
from app.modules.energy.entry_card_schedule import queue_daily_entry_cards
from app.modules.energy.entry_card_signals import (
    ENTRY_CARD_WAKE_CHANNEL,
    EntryCardStage,
)
from app.modules.energy.entry_cards import (
    apply_entry_card_submissions,
    handle_entry_card_action,
)
from app.modules.energy.ledger_notifications import (
    bot_config,
    deliver_notification_receipts,
    deliver_notifications,
)
from app.modules.energy.ledger_schemas import BotDefinition
from app.platform.integrations.feishu.ws_client import FeishuWsClient

logger = logging.getLogger(__name__)
SWEEP_INTERVAL_SECONDS = 30


class _PostgresListener(Protocol):
    def add_termination_listener(
        self, callback: Callable[[object], None], /
    ) -> None: ...

    async def add_listener(
        self,
        channel: str,
        callback: Callable[[object, int, str, str], None],
        /,
    ) -> None: ...


async def _ignore_non_card_events(event_type: str, event: dict[str, Any]) -> None:
    """This application only handles energy card callbacks."""


class EnergyCardWorker:
    """Send, save and update receipts in independent transactions."""

    def __init__(self) -> None:
        self._stop = asyncio.Event()
        self._wake = {stage: asyncio.Event() for stage in EntryCardStage}
        self._connection = FeishuWsClient(
            name="energy-feishu-ws",
            card_action_handler=handle_entry_card_action,
            other_event_dispatcher=_ignore_non_card_events,
        )
        self._offline_since: datetime | None = None
        self._credentials: tuple[str, str] | None = None

    def stop(self) -> None:
        self._stop.set()
        for wake in self._wake.values():
            wake.set()

    async def run(self) -> None:
        try:
            async with asyncio.TaskGroup() as tasks:
                listener = tasks.create_task(self._listen())
                tasks.create_task(self._run_stage(EntryCardStage.SEND, self._send, 600))
                tasks.create_task(self._run_stage(EntryCardStage.SAVE, self._save, 180))
                tasks.create_task(
                    self._run_stage(EntryCardStage.RECEIPT, self._receipt, 600)
                )
                await self._stop.wait()
                listener.cancel()
        finally:
            await self._connection.aclose()

    async def _listen(self) -> None:
        if engine.dialect.driver != "asyncpg":
            logger.warning("能源卡片监听需要 asyncpg，将使用定时扫描")
            return
        while not self._stop.is_set():
            try:
                async with engine.connect() as database:
                    raw = await database.get_raw_connection()
                    connection = cast(_PostgresListener, raw.driver_connection)
                    disconnected = asyncio.Event()
                    connection.add_termination_listener(lambda _: disconnected.set())
                    try:
                        await asyncio.wait_for(
                            connection.add_listener(
                                ENTRY_CARD_WAKE_CHANNEL, self._on_wake
                            ),
                            timeout=5,
                        )
                        # Scan again after subscribing to cover commits before LISTEN.
                        for wake in self._wake.values():
                            wake.set()
                        await disconnected.wait()
                        if not self._stop.is_set():
                            logger.warning("能源卡片监听断开，将重新连接")
                    finally:
                        # Return no LISTEN subscription or callbacks to the shared pool.
                        await database.invalidate()
            except Exception as exc:
                logger.warning(
                    "能源卡片监听连接失败，将使用定时扫描并重新连接 error_type=%s",
                    type(exc).__name__,
                )
            await asyncio.sleep(5)

    def _on_wake(
        self, _connection: object, _pid: int, _channel: str, payload: str
    ) -> None:
        for stage, wake in self._wake.items():
            if stage.value == payload:
                wake.set()
                return

    async def _run_stage(
        self,
        stage: EntryCardStage,
        execute: Callable[[AsyncSession, bool], Awaitable[bool]],
        timeout: int,
    ) -> None:
        wake = self._wake[stage]
        loop = asyncio.get_running_loop()
        next_sweep = loop.time()
        while not self._stop.is_set():
            wait = next_sweep - loop.time()
            if wait > 0:
                with suppress(TimeoutError):
                    await asyncio.wait_for(wake.wait(), timeout=wait)
            if self._stop.is_set():
                return
            wake.clear()
            periodic = loop.time() >= next_sweep
            if periodic:
                next_sweep = loop.time() + SWEEP_INTERVAL_SECONDS
            try:
                async with business_activity("scheduler"), asyncio.timeout(timeout):
                    async with async_session_factory() as session:
                        more = await execute(session, periodic)
                        await session.commit()
                if more:
                    wake.set()
            except MaintenanceActiveError:
                continue
            except Exception:
                logger.exception("能源卡片任务执行失败 stage=%s", stage)

    async def _send(self, session: AsyncSession, _periodic: bool) -> bool:
        await self._sync_connection(session)
        return await deliver_notifications(session, datetime.now(UTC))

    async def _sync_connection(self, session: AsyncSession) -> None:
        config = await bot_config(session)
        bot = (
            BotDefinition.model_validate(config.definition)
            if config
            else BotDefinition()
        )
        credentials = (
            (bot.app_id, config.encrypted_secret)
            if bot.enabled and config and config.encrypted_secret
            else None
        )
        if credentials and self._connection.running and not self._connection.connected:
            if self._offline_since is None:
                self._offline_since = datetime.now(UTC)
                logger.warning("能源飞书回调连接中断，请核实中断期间的填报")
        elif self._offline_since and self._connection.connected:
            logger.info("能源飞书回调已恢复 offline_since=%s", self._offline_since)
            self._offline_since = None
        if credentials == self._credentials and (
            credentials is None or self._connection.running
        ):
            return
        await self._connection.aclose()
        self._credentials = None
        if credentials:
            try:
                secret = decrypt_secret(credentials[1])
            except (AppException, RuntimeError, ValueError):
                logger.warning("能源飞书应用密钥无法解密")
                return
            self._connection.start(credentials[0], secret)
            self._credentials = credentials

    async def _save(self, session: AsyncSession, periodic: bool) -> bool:
        if periodic:
            await queue_daily_entry_cards(session, datetime.now(UTC))
            await session.commit()
        config = await bot_config(session)
        bot = (
            BotDefinition.model_validate(config.definition)
            if config
            else BotDefinition()
        )
        return await apply_entry_card_submissions(session, bot)

    async def _receipt(self, session: AsyncSession, _periodic: bool) -> bool:
        return await deliver_notification_receipts(session, datetime.now(UTC))
