"""Scheduled delivery for the native energy ledger."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.secrets import decrypt_secret
from app.modules.energy.entry_card_schedule import queue_daily_entry_cards
from app.modules.energy.entry_cards import (
    apply_entry_card_submissions,
    handle_entry_card_action,
)
from app.modules.energy.ledger_notifications import bot_config, deliver_notifications
from app.modules.energy.ledger_schemas import BotDefinition
from app.platform.integrations.feishu.ws_client import FeishuWsClient
from app.platform.scheduler import ScheduleConfig, ScheduleStrategy, TaskGenerator

logger = logging.getLogger(__name__)


async def _ignore_non_card_events(event_type: str, event: dict[str, Any]) -> None:
    """This application only handles energy card callbacks."""


class EnergyNotificationDeliveryGenerator(TaskGenerator):
    """Deliver outside the native ledger's transaction-wide calculation lock."""

    name = "energy.notification_delivery"
    schedule = ScheduleConfig(strategy=ScheduleStrategy.INTERVAL, interval_seconds=30)
    timeout_seconds = 600

    def __init__(self) -> None:
        self._connection = FeishuWsClient(
            name="energy-feishu-ws",
            card_action_handler=handle_entry_card_action,
            other_event_dispatcher=_ignore_non_card_events,
        )
        self._credentials: tuple[str, str] | None = None

    async def aclose(self) -> None:
        await self._connection.aclose()
        self._credentials = None

    async def find_due(self, session: AsyncSession) -> list[str]:
        return ["outbox"]

    async def execute_one(self, session: AsyncSession, item: object) -> None:
        await self._sync_connection(session)
        await deliver_notifications(session, datetime.now(UTC))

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
        if credentials == self._credentials and (
            credentials is None or self._connection.running
        ):
            return
        await self.aclose()
        if credentials:
            try:
                secret = decrypt_secret(credentials[1])
            except (AppException, RuntimeError, ValueError):
                logger.warning("能源飞书应用密钥无法解密")
                return
            self._connection.start(credentials[0], secret)
            self._credentials = credentials


class EnergyEntryCollectionGenerator(TaskGenerator):
    """Persist daily dispatches and apply accepted submissions without network I/O."""

    name = "energy.entry_collection"
    schedule = ScheduleConfig(strategy=ScheduleStrategy.INTERVAL, interval_seconds=30)
    timeout_seconds = 180

    async def find_due(self, session: AsyncSession) -> list[str]:
        return ["entry_cards"]

    async def execute_one(self, session: AsyncSession, item: object) -> None:
        await queue_daily_entry_cards(session, datetime.now(UTC))
        config = await bot_config(session)
        bot = (
            BotDefinition.model_validate(config.definition)
            if config
            else BotDefinition()
        )
        await apply_entry_card_submissions(session, bot)
