"""采购合同台账每天在北京时间 06:10 之后刷新一次本地镜像。"""

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from app.modules.procurement.contract_ledger import ContractLedgerValidationError
from app.modules.procurement.contract_ledger_schedule import (
    contract_ledger_daily_sync_task,
    run_contract_ledger_daily_sync,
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


class _Session:
    def __init__(self) -> None:
        self.committed = 0
        self.rolled_back = 0

    async def commit(self) -> None:
        self.committed += 1

    async def rollback(self) -> None:
        self.rolled_back += 1


class _Factory:
    def __init__(self, session: _Session) -> None:
        self.session = session

    async def __aenter__(self) -> _Session:
        return self.session

    async def __aexit__(self, *_args: object) -> bool:
        return False


def _ledger(**overrides: object) -> SimpleNamespace:
    values: dict[str, object] = {
        "id": uuid4(),
        "spreadsheet_token": "Token",
        "updated_by": uuid4(),
        "created_by": uuid4(),
        "last_synced_at": datetime(2026, 12, 14, 6, 12, tzinfo=SHANGHAI),
        "sync_status": "idle",
        "sync_error": "",
        "sync_started_at": None,
        "synced_row_count": 3,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.mark.asyncio
async def test_daily_sync_skips_refreshes_and_recovers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.modules.procurement.contract_ledger_schedule as schedule

    morning = datetime(2026, 12, 15, 7, 0, tzinfo=SHANGHAI)
    released = {"value": False}
    syncing = {"value": False}
    outcome: dict[str, object] = {"mode": "ok"}

    class _Frozen(datetime):
        @classmethod
        def now(cls, tz: object = None) -> datetime:
            if tz is UTC:
                return datetime(2026, 12, 14, 23, 0, tzinfo=UTC)
            return morning

    monkeypatch.setattr(schedule, "datetime", _Frozen)

    async def run_sync(*_args: object, **_kwargs: object) -> SimpleNamespace:
        mode = outcome["mode"]
        if mode == "ledger":
            raise ContractLedgerValidationError("读取失败")
        if mode == "crash":
            raise RuntimeError("db")
        return SimpleNamespace(synced_row_count=4)

    def release(_config: object) -> bool:
        return released["value"]

    def in_progress(_config: object) -> bool:
        return syncing["value"]

    monkeypatch.setattr(schedule, "run_contract_ledger_sync", run_sync)
    monkeypatch.setattr(schedule, "consume_released_stale_sync", release)
    monkeypatch.setattr(schedule, "_sync_in_progress", in_progress)

    async def drive(config: object | None) -> _Session:
        session = _Session()

        async def load(_db: object) -> object | None:
            return config

        monkeypatch.setattr(schedule, "get_contract_ledger_config", load)
        monkeypatch.setattr(
            schedule, "async_session_factory", lambda: _Factory(session)
        )
        await run_contract_ledger_daily_sync()
        return session

    skipped = await drive(None)
    assert skipped.committed == 0

    released["value"] = True
    stale = await drive(_ledger(spreadsheet_token="  "))
    assert stale.committed == 1

    released["value"] = False
    idle = await drive(_ledger(last_synced_at=morning))
    assert idle.committed == 0

    released["value"] = True
    held = await drive(_ledger(last_synced_at=morning))
    assert held.committed == 1

    released["value"] = True
    orphan = await drive(_ledger(updated_by=None, created_by=None))
    assert orphan.committed == 1

    released["value"] = False
    outcome["mode"] = "ok"
    refreshed = await drive(_ledger())
    assert refreshed.committed == 2

    outcome["mode"] = "ledger"
    stopped = await drive(_ledger())
    assert stopped.committed == 2

    outcome["mode"] = "crash"
    failed = await drive(_ledger())
    assert failed.rolled_back == 1
