"""生产模块飞书数据的定时同步入口。

对齐仓储同步机制：每 10 分钟全天高频同步一次（INTERVAL，小表全量
upsert，删除/修改每轮都对齐，无 8-20 点小时 cron 的夜间空窗）；
飞书多维表格记录变更另有 WebSocket 长连接（production/ws_client.py）
秒级触发同步，10 分钟轮次作为其兜底。页面手动同步不受影响。
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production.feishu_sync_events import bitable_source_filter
from app.modules.production.production_feishu_models import ProductionFeishuConfig
from app.modules.production.production_plan_service import sync_config_by_target
from app.platform.scheduler import (
    ScheduleConfig,
    SchedulerEngine,
    SchedulerRegistry,
    ScheduleStrategy,
    TaskDefinition,
    TaskGenerator,
)

_PERIODIC_TARGETS = ("production_plan", "sales_plan", "fl_batch")


def create_production_sheet_engines() -> dict[str, SchedulerEngine]:
    """Keep each worksheet workflow independent of the other schedulers."""
    from app.modules.production.dr_feishu_sync import run_scheduled_dr_sync
    from app.modules.production.fa_feishu_scheduler import run_scheduled_fa_sync
    from app.modules.production.mc_feishu_sheets_sync import run_scheduled_mc_sync

    jobs = {
        "production.mc_feishu_sync": run_scheduled_mc_sync,
        "production.fa_feishu_sync": run_scheduled_fa_sync,
        "production.dr_feishu_sync": run_scheduled_dr_sync,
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
        """返回需要同步的启用中的生产计划/产销计划/FL 批次月表配置 ID。"""
        result = await session.execute(
            select(ProductionFeishuConfig.id).where(
                ProductionFeishuConfig.is_active.is_(True),
                ProductionFeishuConfig.is_deleted.is_(False),
                # 销售计划无独立定时器，与生产计划同节拍对齐飞书；
                # FL 批次月表与生产计划同节拍自动同步
                ProductionFeishuConfig.sync_target.in_(_PERIODIC_TARGETS),
                # FA / MC 的 production_plan 配置实为电子表格，由各自车间同步读取
                bitable_source_filter(),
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
                model.sync_target.in_(_PERIODIC_TARGETS),
                bitable_source_filter(),
            )
        )
        if config is None:
            return
        async with session.begin_nested():
            summary = await sync_config_by_target(config, session)
            if "error" in summary:
                raise RuntimeError("生产飞书定时同步未完成")
        await session.commit()
