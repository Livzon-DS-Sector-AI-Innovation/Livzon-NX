"""采购合同台账每天在北京时间 06:10 之后刷新一次本地镜像。"""

from datetime import datetime
from zoneinfo import ZoneInfo

from app.modules.procurement.contract_ledger_schedule import (
    contract_ledger_daily_sync_task,
    should_refresh_ledger_mirror,
)
from app.platform.scheduler import ScheduleStrategy

SHANGHAI = ZoneInfo("Asia/Shanghai")


def test_daily_sync_checks_every_fifteen_minutes() -> None:
    schedule = contract_ledger_daily_sync_task.schedule
    assert schedule.strategy == ScheduleStrategy.INTERVAL
    assert schedule.interval_seconds == 15 * 60
    assert schedule.timezone == "Asia/Shanghai"
    assert contract_ledger_daily_sync_task.timeout_seconds == 600


def test_mirror_refreshes_once_after_six_ten_even_if_started_later() -> None:
    before_cutoff = datetime(2026, 12, 15, 6, 9, tzinfo=SHANGHAI)
    due = datetime(2026, 12, 15, 6, 20, tzinfo=SHANGHAI)
    afternoon = datetime(2026, 12, 15, 16, 41, tzinfo=SHANGHAI)
    already = datetime(2026, 12, 15, 6, 12, tzinfo=SHANGHAI)
    yesterday = datetime(2026, 12, 14, 6, 12, tzinfo=SHANGHAI)

    assert not should_refresh_ledger_mirror(
        before_cutoff, last_synced_at=None, syncing=False
    )
    assert should_refresh_ledger_mirror(due, last_synced_at=None, syncing=False)
    assert should_refresh_ledger_mirror(due, last_synced_at=yesterday, syncing=False)
    assert should_refresh_ledger_mirror(
        afternoon, last_synced_at=yesterday, syncing=False
    )
    assert not should_refresh_ledger_mirror(
        afternoon, last_synced_at=already, syncing=False
    )
    assert not should_refresh_ledger_mirror(due, last_synced_at=already, syncing=False)
    assert not should_refresh_ledger_mirror(due, last_synced_at=None, syncing=True)
