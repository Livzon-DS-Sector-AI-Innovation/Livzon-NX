"""Own the lock and commit for a production worksheet import."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession


@asynccontextmanager
async def sheet_sync_transaction(
    session: AsyncSession, stage: str
) -> AsyncIterator[None]:
    """Serialize reads and writes to the same destination across entry points."""
    key = func.hashtextextended(f"production.feishu_sheet:{stage}", 0)
    try:
        await session.execute(select(func.pg_advisory_xact_lock(key)))
        yield
        await session.commit()
    except BaseException:
        await session.rollback()
        raise
