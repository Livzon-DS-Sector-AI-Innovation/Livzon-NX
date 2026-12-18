"""生产模块飞书数据的定时同步入口。

对齐仓储同步机制：每 10 分钟全天高频同步一次（INTERVAL，小表全量
upsert，删除/修改每轮都对齐，无 8-20 点小时 cron 的夜间空窗）；
飞书多维表格记录变更另有 WebSocket 长连接（production/ws_client.py）
秒级触发同步，10 分钟轮次作为其兜底。页面手动同步不受影响。
"""

from __future__ import annotations

from asyncio import CancelledError
from typing import Any
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.modules.production.dr_feishu_sync import DR_PRODUCT
from app.modules.production.feishu_sync_events import bitable_source_filter
from app.modules.production.production_feishu_models import ProductionFeishuConfig
from app.modules.production.production_plan_service import sync_config_by_target
from app.modules.production.schedule_feishu_sync import (
    PRODUCT_CODES,
    SCHEDULE_SYNC_TARGET,
)
from app.modules.production.sync_keys import config_key
from app.platform.scheduler import (
    ScheduleConfig,
    SchedulerEngine,
    SchedulerRegistry,
    ScheduleStrategy,
    TaskDefinition,
    TaskGenerator,
)
from app.shared import sync_control as control

_PERIODIC_TARGETS = ("production_plan", "sales_plan", "fl_batch")


def _periodic_source_filter() -> ColumnElement[bool]:
    config = ProductionFeishuConfig
    return or_(
        and_(config.sync_target.in_(_PERIODIC_TARGETS), bitable_source_filter()),
        and_(
            config.sync_target == SCHEDULE_SYNC_TARGET,
            config.product_name.in_(PRODUCT_CODES),
            config.product_name != DR_PRODUCT,  # 已由多拉菌素的定时任务同步
            config.app_id != "",
            config.encrypted_app_secret != "",
            config.bitable_app_token != "",
            config.table_id != "",
        ),
    )


async def run_scheduled_fa450_sync() -> None:
    from app.core.database import async_session_factory
    from app.modules.production.fa450_feishu import fa450_layout, run_scheduled_workbook

    async with async_session_factory() as db:
        await run_scheduled_workbook(db, fa450_layout())


async def run_scheduled_mv_sync() -> None:
    from app.core.database import async_session_factory
    from app.modules.production.fa450_feishu import run_scheduled_workbook
    from app.modules.production.mv_workbook import MV_WORKBOOK

    async with async_session_factory() as db:
        await run_scheduled_workbook(db, MV_WORKBOOK)


def create_production_sheet_engines() -> dict[str, SchedulerEngine]:
    """Keep each worksheet workflow independent of the other schedulers."""
    from app.modules.production.dr_feishu_sync import run_scheduled_dr_sync
    from app.modules.production.fa_feishu_scheduler import run_scheduled_fa_sync
    from app.modules.production.mc_feishu_sheets_sync import run_scheduled_mc_sync

    jobs = {
        "production.mc_feishu_sync": run_scheduled_mc_sync,
        "production.fa_feishu_sync": run_scheduled_fa_sync,
        "production.dr_feishu_sync": run_scheduled_dr_sync,
        "production.fa450_feishu_sync": run_scheduled_fa450_sync,
        "production.mv_feishu_sync": run_scheduled_mv_sync,
    }
    engines: dict[str, SchedulerEngine] = {}
    for name, run_sync in jobs.items():
        registry = SchedulerRegistry()
        registry.register_task(
            TaskDefinition(
                name=name,
                schedule=ScheduleConfig(interval_seconds=600),
                coro=run_sync,
                timeout_seconds=None,
                start_after_interval=True,
            )
        )
        engines[name] = SchedulerEngine(registry)
    return engines


class ProductionPlanFeishuSyncGenerator(TaskGenerator):
    name = "production.plan_feishu_sync"
    schedule = ScheduleConfig(
        strategy=ScheduleStrategy.INTERVAL,
        interval_seconds=600,  # 对齐仓储：10 分钟高频节拍
        timezone="Asia/Shanghai",
    )
    timeout_seconds = 30 * 60
    enabled = True
    settings_toggle_key = ""

    async def find_due(self, session: AsyncSession) -> list[str]:
        """返回需要同步的启用中的计划、批次月表和排产配置 ID。"""
        result = await session.execute(
            select(ProductionFeishuConfig.id).where(
                ProductionFeishuConfig.is_active.is_(True),
                ProductionFeishuConfig.is_deleted.is_(False),
                _periodic_source_filter(),
            )
        )
        return [str(value) for value in result.scalars().all()]

    async def execute_one(self, session: AsyncSession, item: str) -> None:
        model = ProductionFeishuConfig
        config = await session.scalar(
            select(model).where(
                model.id == UUID(item),
                model.is_active.is_(True),
                model.is_deleted.is_(False),
                _periodic_source_filter(),
            )
        )
        if config is None:
            return
        key = config_key(config.product_name, config.sync_target)
        async with control.executing(key, control.DEFAULT) as log:
            if log is None:
                return
            summary = await self._run(session, config)
            control.record_result(log, summary)

    async def _run(
        self, session: AsyncSession, config: ProductionFeishuConfig
    ) -> dict[str, Any]:
        if config.sync_target == SCHEDULE_SYNC_TARGET:
            # 排产存档服务自行提交，失败时回滚，保留下一产品的同步机会。
            try:
                summary = await sync_config_by_target(config, session)
                await session.commit()
            except (Exception, CancelledError):
                await session.rollback()
                raise
            return summary
        async with session.begin_nested():
            summary = await sync_config_by_target(config, session)
            if "error" in summary:
                raise RuntimeError("生产飞书定时同步未完成")
        await session.commit()
        return summary


class ProductionSyncOverrides(TaskGenerator):
    name = "production.source_sync_overrides"
    schedule = ScheduleConfig(interval_seconds=60)

    async def find_due(self, session: AsyncSession) -> list[str]:
        return await control.due(session, "production")

    async def execute_one(self, session: AsyncSession, item: str) -> None:
        from app.modules.production.sync_overview import execute_source

        try:
            await execute_source(session, item, control.CUSTOM)
        except (Exception, CancelledError):
            # The engine reuses this session for the next product.
            await session.rollback()
            raise
