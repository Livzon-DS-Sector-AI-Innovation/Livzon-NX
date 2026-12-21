"""放罐群配置、卡片生命周期及跨周期收口。测试不发送真实消息。"""

from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet

from app.core import secrets
from app.core.exceptions import AppException
from app.modules.production import yield_cards as cards
from app.modules.production import yield_group as group
from tests.modules.production.test_yield_cards import DUMP, NOW
from tests.modules.production.test_yield_cards import group as state
from tests.unit.test_fermentation_board_service import _dr_rows, _mini_rows

BATCH = "DR-2617"


@pytest.fixture(autouse=True)
def production_pair(monkeypatch):
    monkeypatch.setattr(
        "app.modules.production.yield_group.get_settings",
        lambda: SimpleNamespace(APP_ENV="production", is_production=True),
    )


@pytest.fixture
def transport(monkeypatch):
    sent = AsyncMock(return_value=SimpleNamespace(ok=True, message_id="om_mock"))
    update = AsyncMock(return_value=SimpleNamespace(ok=True))
    monkeypatch.setattr(cards.FeishuAuth, "get_token", AsyncMock(return_value="mock"))
    monkeypatch.setattr(cards, "send_feishu_message", sent)
    monkeypatch.setattr(cards, "update_feishu_message", update)
    return sent, update


@pytest.mark.parametrize("same", [True, False])
async def test_same_credentials_and_unrelated_default_do_not_clear(monkeypatch, same):
    cfg = state()
    cfg.config.chat_id = "oc_demo"
    monkeypatch.setattr(secrets, "_get_fernet", lambda: cipher)
    cipher = Fernet(Fernet.generate_key())
    cfg.app = group.YieldApp(
        app_id="cli_demo", encrypted_app_secret=secrets.encrypt_secret("mock")
    )
    cfg.deliveries["d" * 32] = group.Delivery(
        batch="FA-M0",
        planned_at=DUMP.replace(hour=10),
        app_id="cli_demo",
        message_id="om_demo",
    )
    row = SimpleNamespace(id=uuid4(), value=cfg.model_dump_json())
    monkeypatch.setattr(group, "group_row", AsyncMock(return_value=row))
    monkeypatch.setattr(group, "_view", AsyncMock())
    monkeypatch.setattr(group, "record_audit_log", AsyncMock())
    monkeypatch.setattr(group.FeishuAuth, "get_token", AsyncMock(return_value="mock"))
    body = group.YieldGroupUpdate(
        chat_id=cfg.config.chat_id,
        revision=cfg.config.revision,
        default_time=cfg.config.default_time if same else "12:00",
        app_id="cli_demo",
        app_secret="mock",
    )
    await group.save_config(AsyncMock(), "FA", body, uuid4())
    after = group.GroupState.model_validate_json(row.value)
    assert after.deliveries == cfg.deliveries
    if same:
        assert after == cfg
        group.record_audit_log.assert_not_awaited()


async def test_reopen_after_plan_or_line_recovers(transport):
    cfg = state()
    for i, p in enumerate(({BATCH: DUMP}, {}, {BATCH: DUMP}, {BATCH: DUMP})):
        await cards.deliver(cfg, "DR", "app", "mock", NOW + timedelta(minutes=i), p)
    assert transport[0].await_count == 2
    assert sum(not x.closed for x in cfg.deliveries.values()) == 1


async def test_expiry_closes_visible_message(transport):
    cfg = state()
    await cards.deliver(cfg, "DR", "app", "mock", NOW, {BATCH: DUMP})
    await cards.deliver(cfg, "DR", "app", "mock", NOW + timedelta(days=7), {})
    transport[1].assert_awaited_once()
    assert "过期" in transport[1].await_args.kwargs["content"]


async def test_recover_after_retry_delay(transport):
    cfg = state()
    transport[0].side_effect = [TimeoutError() for _ in range(3)] + [
        transport[0].return_value
    ]
    for minute in [0, 1, 2, 3, 35]:
        await cards.deliver(
            cfg, "DR", "app", "mock", NOW + timedelta(minutes=minute), {BATCH: DUMP}
        )
    assert transport[0].await_count == 4
    assert next(iter(cfg.deliveries.values())).message_id


def test_conflicting_plan_never_picks_by_order():
    a, b = _mini_rows(), _mini_rows()
    b[11][5] = "13:00"
    now = datetime(2026, 8, 30, 15)
    for rows in [a + b, b + a]:
        assert "FA-M0" not in cards.due_batches(
            "FA", rows, state(now - timedelta(hours=5)), now, []
        )


def test_zero_is_recorded_for_dr():
    board = cards.board.build_dr_board(
        _dr_rows(),
        [],
        DUMP + timedelta(days=2),
        actuals=[dict(batch_no=BATCH, dump_date="2026-09-03", yield_kg=0)],
    )
    assert board["kpis"]["yield_pending"] == 0
    assert board["kpis"]["month_done_yield_kg"] == 0


async def test_stale_web_entry_cannot_clear_feishu_kg():
    db = AsyncMock()
    saved = SimpleNamespace(id=uuid4(), updated_at=NOW, yield_kg=123.45)
    db.execute.return_value = Mock(scalar_one_or_none=Mock(return_value=saved))
    with pytest.raises(AppException) as conflict:
        await cards.board.upsert_batch_actual(
            db,
            batch_no=BATCH,
            provided_fields={"yield_kg"},
            yield_kg=None,
            expected_version="new",
        )
    assert conflict.value.status_code == 409 and saved.yield_kg == 123.45
    db.commit.assert_not_awaited()


async def test_missing_archive_preserves_recorded_status_for_sent_batch(monkeypatch):
    from app.modules.production import yield_operations as ops

    cfg = state()
    cfg.deliveries["previous"] = group.Delivery(
        batch=BATCH, planned_at=DUMP, app_id="app", message_id="om_demo"
    )
    monkeypatch.setattr(
        cards.board, "load_latest_archive", AsyncMock(return_value=None)
    )
    db = AsyncMock()
    db.scalars.return_value = [SimpleNamespace(batch_no=BATCH, yield_kg=0)]
    info = await cards.load_plans(db, "DR", cfg, NOW)
    row = ops._row(cfg, info, BATCH, NOW, False)
    assert row.reported and not row.can_send and row.quantity is None
    assert row.status == "平台已录入"
    assert info.blocked and not cards.plans.eligible(cfg, NOW, info)


async def test_cross_period_reminder(monkeypatch):
    rows = _mini_rows()
    rows[1] = ["", "", 23, 24, 25, 26]
    t = datetime(2026, 9, 26, 10)
    cfg = state(t)
    cfg.deliveries["k"] = group.Delivery(
        batch="FA-M0", planned_at=t, app_id="app", message_id="om_demo"
    )
    db = AsyncMock()
    db.scalars.return_value = []
    monkeypatch.setattr(
        cards.board,
        "load_latest_archive",
        AsyncMock(return_value=SimpleNamespace(rows=rows)),
    )
    monkeypatch.setattr(cards.board, "get_line_halted_map", AsyncMock(return_value={}))
    reminder = {}
    await cards.pending_batches(
        db, "FA", cfg, t + timedelta(hours=30), reminders=reminder
    )
    assert reminder == {"FA-M0": 24}
