"""Durable Feishu change receipts and coalesced production sync."""

import asyncio
import hashlib
import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, delete, func, not_, or_, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.core.database import async_session_factory
from app.modules.production.dr_feishu_sync import DR_LEDGER_STEPS
from app.modules.production.fa_feishu_scheduler import (
    FA_CONFIG_PRODUCT,
    FA_CONFIG_SYNC_TARGET,
)
from app.modules.production.feishu_snapshot_sync import snapshot_source_key
from app.modules.production.mc_feishu_sheets_sync import MC_CONFIG_PRODUCT
from app.modules.production.production_feishu_models import (
    ProductionFeishuConfig,
    ProductionFeishuSyncEvent,
)
from app.modules.production.production_plan_service import (
    lock_feishu_sync_config,
    sync_config_by_target,
)
from app.platform.scheduler import ScheduleConfig, TaskGenerator

logger = logging.getLogger(__name__)

# 电子表格型目标：只读工作表，不产生多维表格记录变更事件
_SPREADSHEET_TARGETS = ("dr_ledger", "schedule_excel", *DR_LEDGER_STEPS)


def bitable_source_filter() -> ColumnElement[bool]:
    """只保留多维表格数据源。

    FA / MC 车间沿用 production_plan 目标保存各自的电子表格配置（工作表 ID 存在
    table_id），多维表格的读取与订阅接口都读不了它们；识别口径与两个车间同步
    选配置的一致（MC 沿用同一同步目标）。
    """
    config = ProductionFeishuConfig
    return not_(
        and_(
            config.sync_target == FA_CONFIG_SYNC_TARGET,
            config.product_name.in_((FA_CONFIG_PRODUCT, MC_CONFIG_PRODUCT)),
        )
    )


def event_sync_configs() -> tuple[ColumnElement[bool], ...]:
    config = ProductionFeishuConfig
    return (
        config.is_active.is_(True),
        config.is_deleted.is_(False),
        config.app_id != "",
        config.encrypted_app_secret != "",
        config.bitable_app_token != "",
        config.sync_target.not_in(_SPREADSHEET_TARGETS),
        bitable_source_filter(),
    )


async def record_feishu_change(
    session: AsyncSession, app_id: str, base: str, table: str, event_id: str | None
) -> None:
    """Stage only configurations allowed to consume the incoming source."""
    config = ProductionFeishuConfig
    configs = await session.scalars(
        select(config).where(
            *event_sync_configs(),
            config.app_id == app_id,
            config.bitable_app_token == base,
            or_(
                config.table_id == table,
                config.sync_target == "fl_batch",
                and_(config.sync_target == "sales_plan", config.table_id == ""),
            ),
        )
    )
    event_key = hashlib.sha256((event_id or uuid4().hex).encode()).hexdigest()
    from app.modules.production.sync_keys import config_key
    from app.shared.sync_control import allowed_event

    rows = [
        {
            "config_id": item.id,
            "source_key": snapshot_source_key(item),
            "event_key": event_key,
        }
        for item in configs
        if await allowed_event(session, config_key(item.product_name, item.sync_target))
    ]
    if rows:
        await session.execute(
            insert(ProductionFeishuSyncEvent).values(rows).on_conflict_do_nothing()
        )


async def sync_event_batch(session: AsyncSession, config_id: UUID) -> None:
    """Log changes with the corresponding snapshot commit, or defer them together."""
    if not await lock_feishu_sync_config(session, config_id, wait=False):
        return

    event = ProductionFeishuSyncEvent
    now = datetime.now(UTC)
    batch = list(
        (
            await session.scalars(
                select(event)
                .where(
                    event.config_id == config_id,
                    event.completed_at.is_(None),
                    event.next_attempt_at <= now,
                )
                .order_by(event.next_attempt_at, event.event_key)
                .limit(200)
            )
        ).all()
    )
    if not batch:
        return

    config = ProductionFeishuConfig
    current = await session.scalar(
        select(config)
        .where(config.id == config_id, *event_sync_configs())
        .with_for_update(key_share=True)
    )
    source_key = snapshot_source_key(current) if current is not None else None
    due = []
    for item in batch:
        if item.source_key == source_key:
            due.append(item)
        else:
            item.completed_at = now
            item.last_error = "source_no_longer_active"

    if current is None or not due:
        return

    try:
        from app.modules.production.sync_keys import config_key
        from app.shared import sync_control as control

        key = config_key(current.product_name, current.sync_target)
        async with control.executing(key, control.EVENT) as log:
            if log is None:
                for item in due:
                    item.completed_at = now
                    item.last_error = "automatic_disabled"
                return
            async with session.begin_nested(), asyncio.timeout(120):
                summary = await sync_config_by_target(current, session)
                control.record_result(log, summary)
                if not log.success:
                    raise RuntimeError("生产飞书同步未完成")
    except Exception as exc:
        error = type(exc).__name__[:64]
        failed_at = datetime.now(UTC)
        for item in due:
            item.attempts += 1
            delay = min(30 * 2 ** min(item.attempts - 1, 5), 900)
            item.next_attempt_at = failed_at + timedelta(seconds=delay)
            item.last_error = error
        logger.warning("生产飞书事件同步待重试：config=%s error=%s", config_id, error)
    else:
        completed = datetime.now(UTC)
        for item in due:
            item.completed_at = completed
            item.last_error = None
        logger.info("生产飞书事件同步完成：config=%s notices=%d", config_id, len(due))


class ProductionFeishuEventSyncGenerator(TaskGenerator):
    name = "production.feishu_event_sync"
    schedule = ScheduleConfig(interval_seconds=5)
    timeout_seconds = 125

    async def find_due(self, session: AsyncSession) -> list[UUID]:
        event = ProductionFeishuSyncEvent
        now = datetime.now(UTC)
        rows = await session.scalars(
            select(event.config_id)
            .where(event.completed_at.is_(None), event.next_attempt_at <= now)
            .group_by(event.config_id)
            .order_by(func.min(event.next_attempt_at), event.config_id)
            .limit(20)
        )
        return list(rows.all())

    async def execute_one(self, session: AsyncSession, item: UUID) -> None:
        # The scanner never owns the processing transaction or the config lock.
        async with async_session_factory() as worker_session:
            await sync_event_batch(worker_session, item)
            await worker_session.commit()


async def prune_completed_feishu_events() -> None:
    """Keep completed receipt IDs for at least 24 hours."""
    cutoff = datetime.now(UTC) - timedelta(days=1)
    async with async_session_factory() as session:
        limit = (
            select(
                ProductionFeishuSyncEvent.config_id, ProductionFeishuSyncEvent.event_key
            )
            .where(ProductionFeishuSyncEvent.completed_at < cutoff)
            .order_by(ProductionFeishuSyncEvent.completed_at)
            .limit(1000)
        )
        event = ProductionFeishuSyncEvent
        await session.execute(
            delete(event).where(
                tuple_(event.config_id, event.event_key).in_(limit),
            )
        )
        await session.commit()
