"""模拟网关验证产量填报操作，数据库操作全程回滚。"""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.core.exceptions import AppException
from app.modules.production import yield_cards as cards
from app.modules.production import yield_group as settings
from app.modules.production import yield_operations as ops
from tests.modules.production.test_yield_cards import DUMP, NOW, group

B = "DR-2617"


@pytest.fixture
def local(monkeypatch):
    conf = SimpleNamespace(
        APP_ENV="development",
        YIELD_TEST_APP_ID="app",
        YIELD_TEST_CHAT_ID="oc_test",
        is_production=False,
    )
    for module in [settings, cards, ops]:
        monkeypatch.setattr(module, "get_settings", lambda: conf)
    cfg = group()
    cfg.enabled_at = NOW
    row = SimpleNamespace(value=cfg.model_dump_json())
    monkeypatch.setattr(settings, "group_row", AsyncMock(return_value=row))
    monkeypatch.setattr(settings, "beijing_now", lambda: NOW)
    monkeypatch.setattr(ops, "decrypt_secret", lambda x: "mock")
    monkeypatch.setattr(ops, "ensure_yield_listener", AsyncMock(return_value=True))
    monkeypatch.setattr(cards.FeishuAuth, "get_token", AsyncMock(return_value="mock"))
    ok = SimpleNamespace(ok=True, message_id="om_ok")
    monkeypatch.setattr(ops, "reply_feishu_message", AsyncMock(return_value=ok))
    monkeypatch.setattr(cards, "reply_feishu_message", AsyncMock(return_value=ok))
    for method in [
        "send_feishu_message",
        "update_feishu_message",
    ]:
        monkeypatch.setattr(cards, method, AsyncMock(return_value=ok))
    info = ops.plans.Plans(times={B: DUMP}, dates={B: DUMP}, tanks={B: "101"})
    monkeypatch.setattr(cards, "load_plans", AsyncMock(return_value=info))
    db = AsyncMock()
    db.add = Mock()
    db.scalars.return_value = []

    def command(action="resend", key="", reason=""):
        return ops.YieldCommand(
            action=action,
            revision=cfg.config.revision,
            request_id=uuid4(),
            batch=B,
            planned_at=DUMP,
            expected_key=key,
            reason=reason,
        )

    return SimpleNamespace(cfg=cfg, row=row, db=db, cmd=command, info=info, env=conf)


async def run(local, command):
    return await ops.execute(local.db, "DR", command, "测试", uuid4())


async def test_resend_status_and_cooldown_are_visible(local, monkeypatch):
    async def first():
        return (await ops.records(local.db, "DR", "", False)).rows[0]

    before = await first()
    assert before.can_send and not before.reported and not before.resend_block_reason
    assert "推送起点" in before.reason
    assert (await run(local, local.cmd())).ok
    fresh = await first()
    assert fresh.active and not fresh.can_send
    assert "1 分钟" in fresh.resend_block_reason
    assert not (await run(local, local.cmd(key=fresh.key))).ok
    monkeypatch.setattr(settings, "beijing_now", lambda: NOW + timedelta(minutes=1))
    assert (await first()).can_send
    assert (await run(local, local.cmd("cancel", fresh.key, "现场核对"))).ok
    revoked = await first()
    assert revoked.status == "已撤销" and "撤销" in revoked.reason and revoked.can_send
    local.info.recorded[B] = 0
    done = await first()
    assert done.reported and done.quantity is None and not done.can_send
    assert "已录入" in done.resend_block_reason
    cards.send_feishu_message.assert_awaited_once()


@pytest.mark.parametrize(
    ("case", "why"),
    [
        ("future", "未到计划放罐时间"),
        ("removed", "最新排产"),
        ("untimed", "放罐时刻"),
        ("conflict", "多个放罐时间"),
        ("halted", "停产"),
        ("abandoned", "弃种"),
        ("isolated", "当前环境"),
        ("unbound", "绑定"),
        ("old", "90 天"),
    ],
)
def test_blocked_resend_gives_specific_explanation(local, case, why):
    if case == "future":
        local.info.times[B] = NOW + timedelta(hours=2)
    elif case == "removed":
        local.info.times.clear()
    elif case == "untimed":
        local.info.untimed.add(B)
    elif case == "conflict":
        local.info.conflicts.add(B)
    elif case == "halted":
        local.info.blocked = True
    elif case == "abandoned":
        local.info.abandoned.add(B)
    elif case == "isolated":
        local.env.YIELD_TEST_CHAT_ID = "other"
    elif case == "unbound":
        local.cfg.config.chat_id = ""
    elif case == "old":
        local.info.times[B] = NOW - timedelta(days=90, seconds=1)
    row = ops._row(local.cfg, local.info, B, NOW, False)
    assert not row.can_send and why in row.resend_block_reason


def test_expiry_and_failed_delivery_details_are_independent_of_resend(local):
    local.cfg.deliveries["key"] = settings.Delivery(
        batch=B, planned_at=DUMP, app_id="app", reason="发送未确认"
    )
    failed = ops._row(local.cfg, local.info, B, NOW, True)
    assert failed.status == "发送失败" and failed.reason == "发送未确认"
    later = NOW + timedelta(days=8)
    expired = ops._row(local.cfg, local.info, B, later, True)
    assert expired.status == "已过期" and expired.can_send
    assert "截止" in expired.reason and not expired.resend_block_reason


async def test_resend_remind_and_cancel_lock(local, monkeypatch):
    cmd = local.cmd()
    before = await ops.records(local.db, "DR", "", True)
    assert before.rows[0].status == "早于推送起点"
    assert (await run(local, cmd)).ok
    entry = (await ops.records(local.db, "DR", "", True)).rows[0]
    assert entry.active and entry.expires_at == NOW + timedelta(days=7)
    with pytest.raises(AppException):
        await run(local, cmd)
    assert (await run(local, local.cmd("remind", entry.key))).ok
    assert not (await run(local, local.cmd("remind", entry.key))).ok
    with pytest.raises(AppException):
        await run(local, local.cmd("cancel", entry.key))
    cards.update_feishu_message.side_effect = TimeoutError
    assert (await run(local, local.cmd("cancel", entry.key, "测试结束"))).ok
    cfg = settings.GroupState.model_validate_json(local.row.value)
    assert cfg.deliveries[entry.key].closed and cfg.deliveries[entry.key].needs_update
    await cards.deliver(cfg, "DR", "app", "mock", NOW, {B: DUMP})
    cards.send_feishu_message.assert_awaited_once()
    ops.reply_feishu_message.assert_awaited_once()


async def test_resend_keeps_original_on_error(local, monkeypatch):
    assert (await run(local, local.cmd())).ok
    entry = (await ops.records(local.db, "DR", "", True)).rows[0]
    monkeypatch.setattr(settings, "beijing_now", lambda: NOW + timedelta(minutes=2))
    cards.send_feishu_message.side_effect = TimeoutError
    assert not (await run(local, local.cmd(key=entry.key))).ok
    assert (await ops.records(local.db, "DR", "", True)).rows[0].active
    cards.send_feishu_message.side_effect = None
    assert (await run(local, local.cmd(key=entry.key))).ok
    cfg = settings.GroupState.model_validate_json(local.row.value)
    assert (
        cfg.deliveries[entry.key].closed
        and sum(not d.closed for d in cfg.deliveries.values()) == 1
    )
    assert cfg.enabled_at == NOW


async def test_resend_window_does_not_shorten_existing_card(local, monkeypatch):
    sent = DUMP + timedelta(days=89)
    monkeypatch.setattr(settings, "beijing_now", lambda: sent)
    assert (await run(local, local.cmd())).ok

    async def entry():
        return (await ops.records(local.db, "DR", "", True)).rows[0]

    now = sent + timedelta(days=2)
    monkeypatch.setattr(settings, "beijing_now", lambda: now)
    record = await entry()
    assert record.active and record.status == "待填报"
    assert not record.can_send and "90 天" in record.resend_block_reason
    assert "补录" not in record.resend_block_reason
    assert record.expires_at == sent + timedelta(days=7)
    with pytest.raises(AppException):
        await run(local, local.cmd(key=record.key))
    assert (await run(local, local.cmd("remind", record.key))).ok
    local.info.abandoned.add(B)
    assert not (await entry()).active
    local.info.abandoned.clear()
    now = record.expires_at
    assert (await entry()).active
    now += timedelta(seconds=1)
    expired = await entry()
    assert not expired.active and not expired.can_send and expired.status == "已过期"
    cards.send_feishu_message.assert_awaited_once()


@pytest.mark.parametrize(
    "case",
    [
        "app",
        "group",
        "test",
        "offline",
        "halted",
        "conflict",
        "abandoned",
        "recorded",
        "future",
        "untimed",
        "stale",
        "missing",
    ],
)
async def test_reject_unsafe(local, case):
    c = local.cmd()
    if case == "app":
        local.env.YIELD_TEST_APP_ID = "other"
    if case == "group":
        local.env.YIELD_TEST_CHAT_ID = "other"
    if case == "test":
        local.env.APP_ENV = "test"
    if case == "offline":
        ops.ensure_yield_listener.return_value = False
    if case == "halted":
        local.info.blocked = True
    if case == "conflict":
        local.info.conflicts.add(B)
    if case == "abandoned":
        local.info.abandoned.add(B)
    if case == "recorded":
        local.info.recorded[B] = 0
    if case == "future":
        c.planned_at = local.info.times[B] = NOW + timedelta(hours=1)
    if case == "untimed":
        local.info.untimed.add(B)
    if case == "stale":
        c.revision = uuid4()
    if case == "missing":
        local.info.times.clear()
    if case == "offline":
        assert not (await run(local, c)).ok
    else:
        with pytest.raises(AppException):
            await run(local, c)
    cards.send_feishu_message.assert_not_awaited()


async def test_check_trial_production_and_development_isolation(local, monkeypatch):
    monkeypatch.setattr(
        ops,
        "get_feishu_bot_info",
        AsyncMock(return_value=SimpleNamespace(ok=True, app_name="bot")),
    )
    assert (await run(local, local.cmd("check"))).ok
    delivery = settings.Delivery(batch=B, planned_at=DUMP, app_id="app")
    monkeypatch.setattr(cards, "send_trial", AsyncMock(return_value=delivery))
    assert (await run(local, local.cmd("trial"))).ok
    local.env.APP_ENV = "production"
    local.env.YIELD_TEST_CHAT_ID = "oc_another"
    assert (await run(local, local.cmd("trial"))).ok
    local.env.APP_ENV = "development"
    with pytest.raises(AppException) as exc:
        await run(local, local.cmd("trial"))
    assert exc.value.status_code == 403
    assert cards.send_trial.await_count == 2


@pytest.mark.parametrize("case", ["offline", "cache", "rejected", "timeout", "lost"])
async def test_failed_trial_never_reports_success_or_touches_live_cards(
    local, monkeypatch, case
):
    from redis.exceptions import RedisError

    local.env.APP_ENV = "production"
    local.env.is_production = True
    monkeypatch.setattr(cards, "beijing_now", lambda: NOW)
    monkeypatch.setattr(cards, "group_row", settings.group_row)
    monkeypatch.setattr(cards, "decrypt_secret", lambda _: "mock")
    cache = SimpleNamespace(
        get=AsyncMock(return_value=None), set=AsyncMock(return_value=False)
    )
    monkeypatch.setattr(cards, "redis_client", cache)
    if case == "offline":
        ops.ensure_yield_listener.return_value = False
    elif case == "cache":
        cache.get.side_effect = RedisError("unavailable")
    elif case == "rejected":
        cards.send_feishu_message.return_value = SimpleNamespace(ok=False, code=403)
    elif case == "timeout":
        cards.send_feishu_message.side_effect = TimeoutError()
    result = await run(local, local.cmd("trial"))
    assert not result.ok
    assert "未就绪" in result.message or "未确认" in result.message
    assert cards.send_feishu_message.await_count == int(
        case not in ("offline", "cache")
    )
    assert cache.set.await_count == int(case == "lost")
    assert local.row.value == local.cfg.model_dump_json()
    local.db.add.assert_not_called()


async def test_already_recorded_conflict_is_not_an_action_item(local):
    local.info.conflicts.add(B)
    local.info.recorded[B] = 0.0
    await cards.deliver(
        local.cfg, "DR", "app", "mock", NOW, {}, info=local.info, db=local.db
    )
    local.db.add.assert_not_called()
    assert not local.cfg.deliveries
    assert (await ops.records(local.db, "DR", "", True)).rows[0].status == "平台已录入"


async def test_event_db_and_visibility(db_session, local):
    delivery = settings.Delivery(batch=B, planned_at=DUMP, app_id="app")
    cards.record(db_session, "DR", delivery, "飞书已填报", "10.05 kg", "测试")
    await db_session.flush()
    local.info.recorded[B] = 10.05
    result = await ops.records(db_session, "DR", B, True)
    assert result.events[0].note == "10.05 kg" and result.rows[0].quantity == 10.05
    result = await ops.records(db_session, "DR", B, False)
    assert (
        not result.events[0].actor
        and not result.events[0].note
        and result.rows[0].quantity is None
    )
    await db_session.rollback()
    assert not (await ops.records(db_session, "DR", B, False)).events


async def test_production_trial_preserves_report_and_live_card(
    db_session, local, monkeypatch
):
    import json

    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.core.models import ModuleSetting
    from app.modules.production import daily_report_service

    local.env.APP_ENV = "production"
    local.env.is_production = True
    local.env.YIELD_TEST_CHAT_ID = "oc_development"
    key = "qa." + uuid4().hex
    monkeypatch.setattr(settings, "PREFIX", key)
    monkeypatch.setattr(settings, "group_row", cards.group_row)
    monkeypatch.setattr(cards, "beijing_now", lambda: NOW)
    monkeypatch.setattr(cards, "decrypt_secret", lambda _: "mock")
    monkeypatch.setattr(
        cards,
        "active_feishu_user_with_page_permission",
        AsyncMock(return_value=SimpleNamespace(id=None, role="admin", name="测试员")),
    )
    monkeypatch.setattr(cards, "record_audit_log", AsyncMock())
    cache = {}
    monkeypatch.setattr(
        cards,
        "redis_client",
        SimpleNamespace(
            get=AsyncMock(side_effect=cache.get),
            set=AsyncMock(side_effect=lambda k, v, **kw: cache.update({k: v}) or True),
        ),
    )
    number = "DR-" + uuid4().hex[:10]
    local.info.times = local.info.dates = {number: DUMP}
    local.cfg.auto_send = False
    original = uuid4().hex
    local.cfg.deliveries[original] = settings.Delivery(
        app_id="app", batch=number, planned_at=DUMP, sent_at=DUMP, message_id="om_live"
    )
    saved = local.cfg.model_dump_json()
    row = ModuleSetting(key=key + "DR", module="production", value=saved)
    db_session.add(row)
    await db_session.flush()
    day = DUMP.date()
    async with AsyncSession(
        bind=await db_session.connection(),
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    ) as db:
        before = await daily_report_service.read_report(db, day, ["DR"], day)
        cmd = local.cmd("trial")
        cmd.batch = ""
        for _ in range(2):
            assert (await ops.execute(db, "DR", cmd, "试发人", None)).ok
        send = cards.send_feishu_message
        send.assert_awaited_once()
        elements = json.loads(send.await_args.kwargs["content"])["body"]["elements"]
        value = elements[1]["elements"][-1]["behaviors"][0]["value"]
        event = cards._Event.model_validate(
            {
                "context": {"open_chat_id": "oc_test", "open_message_id": "om_ok"},
                "operator": {"union_id": "mock"},
                "action": {
                    "value": value,
                    "form_value": {
                        "dumped_at": DUMP.strftime(cards.FORMAT),
                        "yield_kg": "123.45",
                        "remark": "仅在模拟卡显示",
                    },
                },
            }
        )
        assert (await cards.submit(db, "app", event))["toast"]["type"] == "success"
        assert (await cards.submit(db, "app", event))["toast"]["type"] == "error"
        assert (await daily_report_service.read_report(db, day, ["DR"], day)) == before
        assert row.value == saved
        data = await ops.records(db, "DR", number, True)
        assert data.rows[0].active and not data.rows[0].reported
        assert sorted(e.kind for e in data.events) == ["模拟提交", "模拟试发"]
        assert "123.45" not in str(data) and "仅在模拟卡显示" not in str(data)
        limited = await ops.records(db, "DR", number, False)
        assert not next(e for e in limited.events if e.kind == "模拟提交").actor
        cards.record_audit_log.assert_not_awaited()
        event.context.open_message_id = "om_live"
        event.action.value.yield_card = original
        event.action.form_value.update(yield_kg="42.50", remark="正式记录")
        assert (await cards.submit(db, "app", event))["toast"]["type"] == "success"
        assert (await cards.submit(db, "app", event))["toast"]["type"] == "error"
        cards.record_audit_log.assert_awaited_once()
        model = cards.FermentationBatchActual
        actual = (await db.scalars(select(model).where(model.batch_no == number))).one()
        assert actual.yield_kg == 42.50 and actual.remark == "正式记录"


async def test_db_revoke_then_reissue_and_submit_exactly_once(
    db_session, local, monkeypatch
):
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.core.models import ModuleSetting
    from app.modules.production.models import YieldCardEvent

    key = "qa." + uuid4().hex
    monkeypatch.setattr(settings, "PREFIX", key)
    # Keep the application's internal commits within an outer rollback transaction.
    row = ModuleSetting(key=key + "DR", module="production", value=local.row.value)
    db_session.add(row)
    await db_session.flush()
    monkeypatch.setattr(settings, "group_row", cards.group_row)
    monkeypatch.setattr(cards, "beijing_now", lambda: NOW)
    monkeypatch.setattr(
        cards,
        "active_feishu_user_with_page_permission",
        AsyncMock(return_value=SimpleNamespace(id=None, role="admin", name="test")),
    )
    monkeypatch.setattr(cards, "record_audit_log", AsyncMock())
    number = "TEST" + uuid4().hex[:12]
    local.info = ops.plans.Plans(times={number: DUMP}, dates={number: DUMP})
    cards.load_plans.return_value = local.info
    connection = await db_session.connection()
    async with AsyncSession(
        bind=connection,
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    ) as db:

        async def do(action, expected=""):
            cmd = local.cmd(action, expected, "验证")
            cmd.batch = number
            return await ops.execute(db, "DR", cmd, "test", None)

        assert (await do("resend")).ok
        record = (await ops.records(db, "DR", number, True)).rows[0]
        assert record.active
        assert (await do("cancel", record.key)).ok
        assert (await ops.records(db, "DR", number, True)).rows[0].status == "已撤销"
        monkeypatch.setattr(settings, "beijing_now", lambda: NOW + timedelta(minutes=5))
        assert (await do("resend", record.key)).ok
        fresh = (await ops.records(db, "DR", number, True)).rows[0]
        assert fresh.active and fresh.key != record.key
        evt = cards._Event.model_validate(
            {
                "context": {"open_chat_id": "oc_test", "open_message_id": "om_ok"},
                "operator": {"union_id": "mock"},
                "action": {
                    "value": {"product": "DR", "yield_card": record.key},
                    "form_value": {
                        "dumped_at": DUMP.strftime(cards.FORMAT),
                        "yield_kg": "0",
                        "remark": "验证",
                    },
                },
            }
        )
        assert "已失效" in (await cards.submit(db, "app", evt))["toast"]["content"]
        evt.action.value.yield_card = fresh.key
        reply = await cards.submit(db, "app", evt)
        assert reply["toast"]["type"] == "success"
        text = reply["card"]["data"]["body"]["elements"][0]["text"]["content"]
        assert "放罐产量  0.00 kg" in text and "备注  验证" in text
        assert (await cards.submit(db, "app", evt))["toast"]["type"] == "error"
        model = cards.FermentationBatchActual
        actual = (await db.scalars(select(model).where(model.batch_no == number))).one()
        assert actual.yield_kg == 0 and actual.remark == "验证"
        with pytest.raises(AppException):
            await cards.board.upsert_batch_actual(
                db,
                product_code="DR",
                batch_no=number,
                expected_version="new",
                yield_kg=50,
            )
        version = cards.board.serialize_batch_actual(actual)["version"]
        await cards.board.upsert_batch_actual(
            db,
            product_code="DR",
            batch_no=number,
            expected_version=version,
            provided_fields={"remark"},
            remark="修改备注",
        )
        assert actual.yield_kg == 0 and actual.remark == "修改备注"
        events = await db.scalars(
            select(YieldCardEvent.kind).where(YieldCardEvent.batch == number)
        )
        assert sorted(events) == sorted(
            ["手动补发", "已撤销", "撤销原因", "手动补发", "飞书已填报"]
        )
    await db_session.rollback()
    assert not await db_session.scalar(select(model).where(model.batch_no == number))
    assert not await db_session.scalar(
        select(YieldCardEvent).where(YieldCardEvent.batch == number)
    )


def test_statin_composites_one_pass(monkeypatch):
    from tests.unit.test_fermentation_board_service import _statin_rows

    compute = Mock(wraps=cards.board._statin_batch_timeline)
    monkeypatch.setattr(cards.board, "_statin_batch_timeline", compute)
    info = ops.plans.collect("MV", _statin_rows(), group(), [])
    assert "MV-26069/070" in info.times
    assert compute.call_count <= 2


async def test_no_reopen_of_revoked_card_on_conflicting_archive(local):
    assert (await run(local, local.cmd())).ok
    entry = (await ops.records(local.db, "DR", "", True)).rows[0]
    assert (await run(local, local.cmd("cancel", entry.key, "撤销"))).ok
    cfg = settings.GroupState.model_validate_json(local.row.value)
    local.info.conflicts.add(B)
    await cards.deliver(cfg, "DR", "app", "mock", NOW, {}, info=local.info, db=local.db)
    local.info.conflicts.clear()
    await cards.deliver(
        cfg, "DR", "app", "mock", NOW, {B: DUMP}, info=local.info, db=local.db
    )
    cards.send_feishu_message.assert_awaited_once()


async def test_pause_preserves_sent_and_prevents_auto_reminder(local):
    cfg = local.cfg
    cfg.enabled_at = DUMP
    await cards.deliver(cfg, "DR", "app", "mock", NOW, {B: DUMP})
    cfg.auto_send = False
    reminders = {}
    later = NOW + timedelta(days=2)
    due = await cards.pending_batches(local.db, "DR", cfg, later, reminders=reminders)
    assert due == {B: DUMP} and not reminders
    await cards.deliver(cfg, "DR", "app", "mock", later, due, reminders={B: 24})
    assert not next(iter(cfg.deliveries.values())).closed
    cards.reply_feishu_message.assert_not_awaited()


async def test_same_app_credential_rotation_keeps_card_and_push_start(
    local, monkeypatch
):
    cfg = local.cfg
    cfg.app.app_id = "cli_test"
    local.env.YIELD_TEST_APP_ID = "cli_test"
    cfg.deliveries["original"] = settings.Delivery(
        batch=B, planned_at=DUMP, app_id="cli_test", message_id="om_demo"
    )
    local.row.value = cfg.model_dump_json()
    local.row.id = uuid4()
    monkeypatch.setattr(settings, "decrypt_secret", lambda x: "old")
    monkeypatch.setattr(settings, "encrypt_secret", lambda x: "fernet:v1:mock")
    monkeypatch.setattr(settings, "record_audit_log", AsyncMock())
    monkeypatch.setattr(settings, "_view", AsyncMock())
    body = settings.YieldGroupUpdate(
        **cfg.config.model_dump(), app_id="cli_test", app_secret="replacement"
    )
    await settings.save_config(local.db, "DR", body, uuid4())
    saved = settings.GroupState.model_validate_json(local.row.value)
    assert saved.deliveries == cfg.deliveries and saved.enabled_at == cfg.enabled_at
    assert (
        saved.config.revision != cfg.config.revision
        and "replacement" not in local.row.value
    )
    assert "replacement" not in str(settings.record_audit_log.await_args)
    assert not cards.update_feishu_message.called


async def test_disabled_environment_cannot_join_or_submit(local, monkeypatch):
    local.env.YIELD_TEST_CHAT_ID = "oc_other"
    monkeypatch.setattr(cards, "group_row", settings.group_row)
    await cards.process_product(local.db, "DR", NOW, set())
    cards.load_plans.assert_not_awaited()
    assert not (await ops.records(local.db, "DR", "", False)).allowed
    command = local.cmd()
    with pytest.raises(AppException):
        await run(local, command)
    ops.ensure_yield_listener.assert_not_awaited()
