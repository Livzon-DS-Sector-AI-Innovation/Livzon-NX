"""生产计划相关同步只处理多维表格数据源（PostgreSQL）。"""

from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production import scheduled as plan_scheduled
from app.modules.production.production_feishu_models import ProductionFeishuConfig
from app.modules.production.scheduled import ProductionPlanFeishuSyncGenerator


async def test_periodic_plan_sync_skips_spreadsheet_configs(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FA / MC 车间沿用 production_plan 目标保存电子表格配置，多维表格同步读不了。"""
    base = f"demo-{uuid4().hex}"

    def config(name: str, target: str = "production_plan") -> ProductionFeishuConfig:
        values: dict[str, Any] = {
            "product_name": name,
            "app_id": "demo-app",
            "bitable_app_token": base,
            "table_id": "tblDemoTable0000",
            "encrypted_app_secret": "demo-encrypted",
            "sync_target": target,
            "is_active": True,
        }
        return ProductionFeishuConfig(**values)

    bitable_plan = config("洛伐他汀")
    sales_plan = config("sales", "sales_plan")
    fa_sheet = config("L-苯丙氨酸")
    mc_sheet = config("霉酚酸")
    db_session.add_all([bitable_plan, sales_plan, fa_sheet, mc_sheet])
    await db_session.flush()

    due = {
        UUID(item)
        for item in await ProductionPlanFeishuSyncGenerator().find_due(db_session)
    }
    assert {bitable_plan.id, sales_plan.id} <= due
    assert {fa_sheet.id, mc_sheet.id}.isdisjoint(due)

    synced: list[str] = []

    async def sync(
        current: ProductionFeishuConfig, session: AsyncSession
    ) -> dict[str, int]:
        synced.append(current.product_name)
        return {}

    monkeypatch.setattr(plan_scheduled, "sync_config_by_target", sync)
    generator = ProductionPlanFeishuSyncGenerator()
    # 配置在扫描之后才变成电子表格时，执行前还要再拦一次
    await generator.execute_one(db_session, str(fa_sheet.id))
    await generator.execute_one(db_session, str(mc_sheet.id))
    assert synced == []
    await generator.execute_one(db_session, str(bitable_plan.id))
    assert synced == ["洛伐他汀"]
