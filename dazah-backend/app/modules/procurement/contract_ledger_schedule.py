"""每天刷新采购合同台账的本地镜像。页面只读镜像，不在打开时访问飞书。"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from app.core.database import async_session_factory
from app.modules.procurement.contract_ledger import (
    ContractLedgerError,
    _sync_in_progress,
    consume_released_stale_sync,
    get_contract_ledger_config,
    run_contract_ledger_sync,
)
from app.platform.scheduler import ScheduleConfig, ScheduleStrategy, TaskDefinition

logger = logging.getLogger(__name__)

SHANGHAI = ZoneInfo("Asia/Shanghai")
DAILY_SYNC_HOUR = 6
DAILY_SYNC_MINUTE = 10


def should_refresh_ledger_mirror(
    now: datetime,
    *,
    last_synced_at: datetime | None,
    syncing: bool,
) -> bool:
    """北京时间每天 06:10 之后刷新一次。当天已经成功同步过就跳过。"""
    local_now = now.astimezone(SHANGHAI)
    cutoff = local_now.replace(
        hour=DAILY_SYNC_HOUR,
        minute=DAILY_SYNC_MINUTE,
        second=0,
        microsecond=0,
    )
    if syncing or local_now < cutoff:
        return False
    if last_synced_at is None:
        return True
    synced_on = last_synced_at.astimezone(SHANGHAI).date()
    return synced_on < local_now.date()


async def run_contract_ledger_daily_sync() -> None:
    now = datetime.now(SHANGHAI)
    async with async_session_factory() as session:
        config = await get_contract_ledger_config(session)
        if config is None or not config.spreadsheet_token.strip():
            if config is not None and consume_released_stale_sync(config):
                await session.commit()
            return
        config_id = config.id
        user_id = config.updated_by or config.created_by
        last_synced_at = config.last_synced_at
        syncing = _sync_in_progress(config)
        released = consume_released_stale_sync(config)
        if not should_refresh_ledger_mirror(
            now,
            last_synced_at=last_synced_at,
            syncing=syncing,
        ):
            if released:
                await session.commit()
            return
        if user_id is None:
            if released:
                await session.commit()
            logger.warning("Contract ledger daily sync skipped: config has no owner")
            return
        config.sync_status = "syncing"
        config.sync_error = ""
        config.sync_started_at = datetime.now(UTC)
        await session.commit()
        try:
            result = await run_contract_ledger_sync(
                session,
                config_id=config_id,
                user_id=user_id,
            )
            await session.commit()
            logger.info(
                "Contract ledger daily mirror refreshed: %s rows",
                result.synced_row_count,
            )
        except ContractLedgerError:
            await session.commit()
            logger.warning("Contract ledger daily sync stopped")
        except Exception:
            logger.exception("Contract ledger daily sync failed")
            await session.rollback()


contract_ledger_daily_sync_task = TaskDefinition(
    name="procurement.contract_ledger_daily_sync",
    schedule=ScheduleConfig(
        strategy=ScheduleStrategy.INTERVAL,
        interval_seconds=15 * 60,
    ),
    coro=run_contract_ledger_daily_sync,
    timeout_seconds=600,
    module="procurement",
)
