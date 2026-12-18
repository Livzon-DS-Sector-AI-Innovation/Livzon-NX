"""生产计划飞书表定时同步生成器测试（节拍/过滤/执行分发）。"""

from __future__ import annotations

import uuid
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.modules.production import scheduled as plan_scheduled
from app.modules.production.production_feishu_models import ProductionFeishuConfig
from app.modules.production.scheduled import ProductionPlanFeishuSyncGenerator


@pytest.fixture
def sync_guard(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """隔离同步策略的独立数据库事务，保留执行结果统计。"""
    guard = MagicMock()
    monkeypatch.setattr(plan_scheduled.control, "executing", guard)
    return guard


def test_schedule_is_ten_minute_interval_all_day() -> None:
    """对齐仓储同步机制：10 分钟 INTERVAL 高频节拍，全天无夜间空窗。"""
    gen = ProductionPlanFeishuSyncGenerator()
    assert gen.schedule.timezone == "Asia/Shanghai"
    assert gen.schedule.strategy.value == "interval"
    assert gen.schedule.interval_seconds == 600


async def test_find_due_returns_only_active_plan_configs() -> None:
    """只同步启用中、未删除、target=production_plan/sales_plan/fl_batch 的配置。"""
    session = MagicMock()
    ids = [uuid.uuid4(), uuid.uuid4()]
    result = MagicMock()
    result.scalars.return_value.all.return_value = ids
    session.execute = AsyncMock(return_value=result)

    due = await ProductionPlanFeishuSyncGenerator().find_due(session)

    assert due == [str(i) for i in ids]
    # 确认查询带了过滤条件（active / 未删除 / sync_target 含计划与 FL 批次）
    stmt = session.execute.call_args.args[0]
    compiled = stmt.compile()
    assert "is_active" in str(compiled)
    assert "is_deleted" in str(compiled)
    assert "sync_target IN" in str(compiled)
    # expanding IN 的参数值为列表，展开后校验三类目标都在过滤范围内
    param_values: set[Any] = set()
    for value in compiled.params.values():
        if isinstance(value, (list, tuple)):
            param_values.update(value)
        else:
            param_values.add(value)
    targets = {"production_plan", "sales_plan", "fl_batch", "schedule_excel"}
    assert targets <= param_values


@pytest.mark.parametrize(
    ("target", "name", "source"),
    [
        ("production_plan", "生产计划", "production:plan:plan"),
        ("schedule_excel", "霉酚酸", "production:schedule:MC"),
    ],
)
async def test_execute_one_dispatches_sync_by_target(
    monkeypatch: pytest.MonkeyPatch,
    sync_guard: MagicMock,
    target: str,
    name: str,
    source: str,
) -> None:
    """执行时按配置分发到同步逻辑。"""
    config = ProductionFeishuConfig(
        id=uuid.uuid4(), product_name=name, sync_target=target
    )
    session = MagicMock()
    session.scalar = AsyncMock(return_value=config)
    session.commit = AsyncMock()

    called: dict[str, Any] = {}

    async def fake_sync(cfg: Any, sess: Any) -> dict[str, Any]:
        called["config_id"] = cfg.id
        return {"rows": 3}

    monkeypatch.setattr(plan_scheduled, "sync_config_by_target", fake_sync)

    await ProductionPlanFeishuSyncGenerator().execute_one(session, str(config.id))

    sync_guard.assert_called_once_with(source, plan_scheduled.control.DEFAULT)
    log = sync_guard.return_value.__aenter__.return_value
    assert log.rows == 3
    assert log.success is True
    assert called["config_id"] == config.id
    session.commit.assert_awaited_once()
    if target == "schedule_excel":
        session.begin_nested.assert_not_called()


async def test_default_schedule_skips_when_guard_declines(
    monkeypatch: pytest.MonkeyPatch, sync_guard: MagicMock
) -> None:
    """已有自定义策略或数据源正在同步时，默认任务不重复执行。"""
    config = ProductionFeishuConfig(
        id=uuid.uuid4(), product_name="美伐他汀", sync_target="schedule_excel"
    )
    session = MagicMock()
    session.scalar = AsyncMock(return_value=config)
    session.commit = AsyncMock()
    sync_guard.return_value.__aenter__.return_value = None
    sync = AsyncMock()
    monkeypatch.setattr(plan_scheduled, "sync_config_by_target", sync)

    await ProductionPlanFeishuSyncGenerator().execute_one(session, str(config.id))

    sync_guard.assert_called_once_with(
        "production:schedule:MV", plan_scheduled.control.DEFAULT
    )
    sync.assert_not_awaited()
    session.commit.assert_not_awaited()


async def test_failed_schedule_rolls_back(
    monkeypatch: pytest.MonkeyPatch, sync_guard: MagicMock
) -> None:
    config = ProductionFeishuConfig(
        id=uuid.uuid4(), product_name="霉酚酸", sync_target="schedule_excel"
    )
    session = MagicMock()
    session.scalar = AsyncMock(return_value=config)
    session.rollback = AsyncMock()
    monkeypatch.setattr(
        plan_scheduled, "sync_config_by_target",
        AsyncMock(side_effect=ValueError("模拟排产模板错误")),
    )

    with pytest.raises(ValueError, match="模拟排产模板错误"):
        await ProductionPlanFeishuSyncGenerator().execute_one(session, str(config.id))
    sync_guard.assert_called_once_with(
        "production:schedule:MC", plan_scheduled.control.DEFAULT
    )
    session.rollback.assert_awaited_once()


async def test_execute_one_skips_missing_config(monkeypatch: Any) -> None:
    """配置已被删除时静默跳过，不触发同步。"""
    session = MagicMock()
    session.scalar = AsyncMock(return_value=None)

    async def fail_sync(cfg: Any, sess: Any) -> dict[str, Any]:
        raise AssertionError("配置不存在时不应触发同步")

    monkeypatch.setattr(plan_scheduled, "sync_config_by_target", fail_sync)

    await ProductionPlanFeishuSyncGenerator().execute_one(session, str(uuid.uuid4()))
