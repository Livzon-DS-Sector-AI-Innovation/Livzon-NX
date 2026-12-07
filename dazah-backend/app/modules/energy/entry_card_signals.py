"""Commit-scoped wakeups for the durable energy card queue."""

from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

ENTRY_CARD_WAKE_CHANNEL = "energy_entry_cards"


class EntryCardStage(StrEnum):
    SEND = "send"
    SAVE = "save"
    RECEIPT = "receipt"


async def wake_entry_card_stage(db: AsyncSession, stage: EntryCardStage) -> None:
    """PostgreSQL delivers this signal only if the surrounding transaction commits."""
    await db.execute(select(func.pg_notify(ENTRY_CARD_WAKE_CHANNEL, stage.value)))
