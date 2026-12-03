"""安全模块调度注册与妙搭同步循环守护测试。

原作业票气体复检催办已随作业票引擎下线；证件/承诺推送仍由统一调度引擎
注册。妙搭作业票镜像同步改为自建 60 秒循环（不依赖调度引擎）。
"""

import asyncio

import pytest

from app.modules.administration.scheduled import (
    AdministrationFeishuReadSyncGenerator,
)
from app.modules.safety.scheduled import (
    SafetyCertificateExpiryReminderGenerator,
    SafetyCommitmentPushGenerator,
)
from app.platform.scheduler.registry import SchedulerRegistry


def test_multi_batch_generators_register_with_unique_names() -> None:
    cert_gen = SafetyCertificateExpiryReminderGenerator()
    push_gen = SafetyCommitmentPushGenerator()
    admin_gen = AdministrationFeishuReadSyncGenerator()

    assert cert_gen.name == "safety.cert_expiry_daily"
    assert push_gen.name == "safety.commitment_daily_push"
    assert admin_gen.name == "administration.feishu_read_sync"

    registry = SchedulerRegistry()
    for gen in (cert_gen, push_gen, admin_gen):
        registry.register_generator(gen)

    for gen in (cert_gen, push_gen, admin_gen):
        with pytest.raises(ValueError):
            registry.register_generator(gen)


async def test_miao_permit_sync_loop_is_stoppable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """妙搭同步循环：可被 stop 事件快速唤醒退出（不真正同步）。"""
    from app.modules.safety import scheduled as safety_scheduled

    calls: list[str] = []

    async def fake_sync(db: object) -> dict[str, object]:
        calls.append("sync")
        return {"status": "skipped", "synced": 0, "removed": 0, "error": None}

    monkeypatch.setattr(
        "app.modules.safety.service.miao_permit_sync.sync_miao_permits",
        fake_sync,
    )
    # 用极短间隔把循环跑起来再停
    monkeypatch.setattr(safety_scheduled, "MIAO_SYNC_INTERVAL_SECONDS", 0)
    safety_scheduled._miao_sync_stop.clear()
    task = asyncio.create_task(safety_scheduled.miao_permit_sync_loop())
    await asyncio.sleep(0.2)
    safety_scheduled.stop_miao_permit_sync()
    await asyncio.wait_for(task, timeout=5)
    assert calls, "循环应至少执行一轮"
    assert safety_scheduled._miao_sync_stop.is_set()
