"""设备巡检飞书镜像同步调度器。

增量：每 5 分钟按水位同步各启用车间三张表（今日巡检 / 历史记录 /
设备档案）；全量：每天 03:10 全表对账（补漏 + 删除对账）。
每个启用车间一个任务项，单车间失败不影响其他车间。未配置的
车间静默跳过。
"""

from __future__ import annotations

import logging
from asyncio import CancelledError
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.equipment.service import inspection_feishu_config as feishu_config
from app.modules.equipment.service import inspection_feishu_mirror as mirror
from app.platform.scheduler import ScheduleConfig, ScheduleStrategy, TaskGenerator
from app.shared import sync_control as control

logger = logging.getLogger(__name__)


class InspectionFeishuMirrorSyncGenerator(TaskGenerator):
    """每 5 分钟增量同步各车间设备巡检飞书多维表格镜像。"""

    name = "equipment.inspection_feishu_mirror_sync"
    schedule = ScheduleConfig(
        strategy=ScheduleStrategy.INTERVAL,
        interval_seconds=300,
        timezone="Asia/Shanghai",
    )

    async def find_due(self, session: AsyncSession) -> list[Any]:
        return await feishu_config.list_enabled_workshops(session)

    async def execute_one(self, session: AsyncSession, item: Any) -> None:
        workshop_code = str(item)
        results = await run_mirror(
            session, "inspection", workshop_code, control.DEFAULT
        )
        logger.info(
            "inspection feishu mirror incremental sync [%s]: %s",
            workshop_code,
            results,
        )


class InspectionFeishuMirrorFullSyncGenerator(TaskGenerator):
    """每天 03:10 各启用车间全量对账（补漏 + 删除飞书侧已删行）。"""

    name = "equipment.inspection_feishu_mirror_full_sync"
    schedule = ScheduleConfig(
        strategy=ScheduleStrategy.FIXED_TIME,
        time_of_day="03:10",
        timezone="Asia/Shanghai",
    )

    async def find_due(self, session: AsyncSession) -> list[Any]:
        return await feishu_config.list_enabled_workshops(session)

    async def execute_one(self, session: AsyncSession, item: Any) -> None:
        workshop_code = str(item)
        results = await run_mirror(session, "inspection", workshop_code, control.FULL)
        logger.info(
            "inspection feishu mirror full sync [%s]: %s",
            workshop_code,
            results,
        )


class RepairLedgerMirrorSyncGenerator(TaskGenerator):
    """每 30 分钟镜像同步各启用车间的飞书检修台账。

    检修表数据量小，采用整表拉取 + UPSERT + 删除对账的幂等全量同步；
    每个启用车间一个任务项，单车间失败不影响其他车间。
    """

    name = "equipment.repair_ledger_mirror_sync"
    schedule = ScheduleConfig(
        strategy=ScheduleStrategy.INTERVAL,
        interval_seconds=1800,
        timezone="Asia/Shanghai",
    )

    async def find_due(self, session: AsyncSession) -> list[Any]:
        from app.modules.equipment.service import repair_ledger

        return await repair_ledger.list_enabled_workshops(session)

    async def execute_one(self, session: AsyncSession, item: Any) -> None:
        workshop_code = str(item)
        results = await run_mirror(
            session, "maintenance", workshop_code, control.DEFAULT
        )
        logger.info("repair ledger mirror sync [%s]: %s", workshop_code, results)


class SparePartHardwareSyncGenerator(TaskGenerator):
    """每小时把仓储五金镜像同步到设备备件台账（按车间聚合批次）。"""

    name = "equipment.spare_part_hardware_sync"
    schedule = ScheduleConfig(
        strategy=ScheduleStrategy.INTERVAL,
        interval_seconds=3600,
        timezone="Asia/Shanghai",
    )

    async def find_due(self, session: AsyncSession) -> list[Any]:
        return ["all"]

    async def execute_one(self, session: AsyncSession, item: Any) -> None:
        from app.modules.equipment.service import spare_part_sync

        results = await spare_part_sync.sync_all(session)
        await session.commit()
        logger.info("spare part hardware sync: %s", results)


class EquipmentHealthSnapshotGenerator(TaskGenerator):
    """每天 03:30 生成设备健康快照并执行预警检查（跳变通知/重复故障建单）。"""

    name = "equipment.health_snapshot"
    schedule = ScheduleConfig(
        strategy=ScheduleStrategy.FIXED_TIME,
        time_of_day="03:30",
        timezone="Asia/Shanghai",
    )

    async def find_due(self, session: AsyncSession) -> list[Any]:
        return ["all"]

    async def execute_one(self, session: AsyncSession, item: Any) -> None:
        from app.modules.equipment.service.health import generate_daily_snapshots

        stats = await generate_daily_snapshots(session)
        await session.commit()
        logger.info("equipment health snapshot: %s", stats)


class EquipmentMonthlyHealthReportGenerator(TaskGenerator):
    """每月 1 日 08:00 生成上月设备健康报告（SQL 聚合 + LLM 叙述）。"""

    name = "equipment.monthly_health_report"
    schedule = ScheduleConfig(
        strategy=ScheduleStrategy.CRON,
        expression="0 8 1 * *",
        timezone="Asia/Shanghai",
    )

    async def find_due(self, session: AsyncSession) -> list[Any]:
        from app.modules.equipment.service.monthly_report import previous_month

        return [previous_month()]

    async def execute_one(self, session: AsyncSession, item: Any) -> None:
        from app.modules.equipment.service.monthly_report import (
            generate_monthly_report,
        )

        report_month = str(item)
        report = await generate_monthly_report(session, report_month)
        await session.commit()
        logger.info(
            "equipment monthly health report generated: %s", report.report_month
        )


class SparePartPurchaseScanGenerator(TaskGenerator):
    """每天 07:30 扫描备件安全线，生成/更新采购建议。"""

    name = "equipment.spare_part_purchase_scan"
    schedule = ScheduleConfig(
        strategy=ScheduleStrategy.FIXED_TIME,
        time_of_day="07:30",
        timezone="Asia/Shanghai",
    )

    async def find_due(self, session: AsyncSession) -> list[Any]:
        return ["all"]

    async def execute_one(self, session: AsyncSession, item: Any) -> None:
        from app.modules.equipment.service.purchase_suggestion import (
            notify_low_stock_summary,
            scan_and_suggest,
        )

        stats = await scan_and_suggest(session)
        await notify_low_stock_summary(session)
        await session.commit()
        logger.info("spare part purchase scan: %s", stats)


async def run_mirror(
    session: AsyncSession, group: str, code: str, trigger: str
) -> dict[str, Any]:
    from app.modules.equipment.service import repair_ledger

    async with control.executing(f"equipment:{group}:{code}", trigger) as log:
        if log is None:
            return {}
        if group == "inspection":
            result = await mirror.sync_all(
                session, code, incremental=trigger != control.FULL
            )
        else:
            result = await repair_ledger.sync_enabled(session, code)
        control.record_result(log, result)
        await session.commit()
        return result


class EquipmentSyncOverrides(TaskGenerator):
    name = "equipment.source_sync_overrides"
    schedule = ScheduleConfig(interval_seconds=60)

    async def find_due(self, session: AsyncSession) -> list[str]:
        return await control.due(session, "equipment")

    async def execute_one(self, session: AsyncSession, item: str) -> None:
        from app.modules.equipment.service import repair_ledger, workshop

        _, group, code = item.split(":", 2)
        if code not in {shop.code for shop in await workshop.list_enabled(session)}:
            return
        active = (
            await feishu_config.is_mirror_enabled(session, code)
            if group == "inspection"
            else await repair_ledger.is_sync_enabled(session, code)
        )
        if active:
            try:
                await run_mirror(session, group, code, control.CUSTOM)
            except (Exception, CancelledError):
                await session.rollback()
                raise
