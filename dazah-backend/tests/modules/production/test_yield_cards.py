import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.modules.production import schedule_planned_events as plan
from app.modules.production import ws_client
from app.modules.production import yield_cards as cards
from app.modules.production.yield_group import GroupState, YieldApp, YieldGroupConfig
from tests.modules.production.test_schedule_planned_events import _mc_rows
from tests.unit.test_fermentation_board_service import (
    _dr_rows,
    _mini_rows,
    _statin_rows,
)

DUMP = datetime(2026, 9, 3, 23, 30)
NOW = DUMP + timedelta(minutes=12)


@pytest.fixture(autouse=True)
def production_pair(monkeypatch):
    monkeypatch.setattr(
        "app.modules.production.yield_group.get_settings",
        lambda: SimpleNamespace(APP_ENV="production", is_production=True),
    )


def group(now=NOW):
    return GroupState(
        config=YieldGroupConfig(
            chat_id="oc_test", default_time="23:30", revision=uuid4()
        ),
        enabled_at=now - timedelta(hours=2),
        app=YieldApp(app_id="app", encrypted_app_secret="mock"),
    )


@pytest.mark.parametrize("fixed", [None, "14:00"])
def test_stored_group_config_remains_readable_by_previous_release(fixed):
    # 上一版只允许 config 中存在这三个字段，连新增的空值也会拒绝。
    source = json.loads(group().model_dump_json())
    source["config"]["push_time"] = fixed
    saved = GroupState.model_validate(source).model_dump_json()
    data = json.loads(saved)
    assert set(data["config"]) == {"chat_id", "default_time", "revision"}
    assert data.get("push_time") == fixed
    assert GroupState.model_validate_json(saved).model_dump_json() == saved


def test_schedule_sends_at_planned_dump_or_default_beijing_time():
    rows = _dr_rows()
    state = group()
    assert not cards.due_batches("DR", rows, state, DUMP - timedelta(seconds=1), [])
    assert cards.due_batches("DR", rows, state, DUMP, [])["DR-2617"] == DUMP
    assert "DR-2617" not in cards.due_batches("DR", rows, state, NOW, ["2617"])
    assert not cards.due_batches("DR", rows, group(NOW + timedelta(days=1)), NOW, [])
    fa = datetime(2026, 8, 30, 10)
    assert cards.due_batches("FA", _mini_rows(), group(fa), fa, []) == {"FA-M0": fa}
    mv = datetime(2026, 6, 12, 16)
    assert cards.due_batches("MV", _statin_rows(), group(mv), mv, []) == {
        "MV-26069/070": mv
    }
    assert not cards.due_batches("MV", _statin_rows(), group(mv), mv, ["MV-26070"])


@pytest.mark.parametrize("product", ["FA", "TY", "LV", "MV", "MC", "DR"])
def test_custom_push_uses_dump_date_without_replacing_plan(monkeypatch, product):
    planned = datetime(2026, 8, 30, 10)
    push = planned.replace(hour=14)
    batch = product + "-26001"
    event = plan.PlannedEvent(plan.DUMP, batch, "", planned.date(), planned.time())
    monkeypatch.setattr(plan, "planned_dumps", lambda *_: [event])
    state = group(push)  # 放罐后、推送前绑定
    state.push_time = "14:00"
    assert not cards.due_batches(product, [], state, push - timedelta(seconds=1), [])
    assert cards.due_batches(product, [], state, push, []) == {batch: planned}
    assert not cards.due_batches(product, [], state, push, [batch])
    assert not cards.due_batches(product, [], state, push + cards.VALIDITY, [])
    state.enabled_at = push + timedelta(seconds=1)
    assert not cards.due_batches(product, [], state, state.enabled_at, [])


def test_early_and_late_push_keep_fallback_and_combined_batches():
    state = group(DUMP)
    state.push_time = "23:59"
    rows = _dr_rows()
    assert not cards.due_batches("DR", rows, state, DUMP, [])
    assert (
        cards.due_batches("DR", rows, state, DUMP + timedelta(minutes=30), [])[
            "DR-2617"
        ]
        == DUMP
    )
    midnight = datetime(2026, 6, 12)
    state = group(midnight)
    state.push_time = "00:00"
    state.config.default_time = None
    assert cards.due_batches("MV", _statin_rows(), state, midnight, []) == {
        "MV-26069/070": midnight.replace(hour=16)
    }


def test_mc_missing_time_does_not_use_display_default():
    rows = _mc_rows()
    rows[11][2] = "MC-26001"
    event = plan.planned_dumps("MC", rows)[0]
    assert event.planned_time is None
    now = datetime.combine(event.planned_date, DUMP.time())
    state = group(now)
    assert "MC-26001" in cards.due_batches("MC", rows, state, now, [])
    state.config.default_time = None
    state.push_time = "23:30"
    assert not cards.due_batches("MC", rows, state, now, [])


@pytest.fixture
def gateway(monkeypatch):
    monkeypatch.setattr(cards.FeishuAuth, "get_token", AsyncMock(return_value="mock"))
    result = SimpleNamespace(ok=True, message_id="om_example", code=0)
    send, update = AsyncMock(return_value=result), AsyncMock(return_value=result)
    monkeypatch.setattr(cards, "send_feishu_message", send)
    monkeypatch.setattr(cards, "update_feishu_message", update)
    return send, update


async def test_push_change_keeps_sent_card_open_without_resending(gateway):
    send, update = gateway
    planned = datetime(2026, 8, 30, 10)
    state = group(planned)
    state.config.default_time = None
    state.push_time = "14:00"
    rows = _mini_rows()
    push = planned.replace(hour=14)
    assert not cards.due_batches("FA", rows, state, push - timedelta(seconds=1), [])
    due = cards.due_batches("FA", rows, state, push, [])
    await cards.deliver(state, "FA", "app", "mock", push, due)
    elements = json.loads(send.await_args.kwargs["content"])["body"]["elements"]
    assert "计划放罐  2026-08-30 10:00" in elements[0]["text"]["content"]
    assert elements[1]["elements"][0]["default_value"] == "2026-08-30 10:00"
    state.enabled_at = push + timedelta(minutes=10)
    state.config.revision = uuid4()
    state.push_time = "15:00"
    for now in [state.enabled_at, planned.replace(hour=15)]:
        pending = cards.due_batches("FA", rows, state, now, [])
        assert pending == {"FA-M0": planned}
        await cards.deliver(state, "FA", "app", "mock", now, pending)
    send.assert_awaited_once()
    update.assert_not_awaited()
    assert list(state.deliveries) == [send.await_args.kwargs["uuid"]]
    assert not cards.due_batches("FA", rows, state, now, ["FA-M0"])
    await cards.deliver(state, "FA", "app", "mock", now, {})
    update.assert_awaited_once()


async def test_group_delivery_dedup_retry_and_reschedule(gateway):
    send, update = gateway
    state = group()
    send.side_effect = [TimeoutError(), send.return_value]
    for _ in range(3):
        await cards.deliver(state, "DR", "app", "mock", NOW, {"DR-2617": DUMP})
    assert send.await_count == 2
    request = send.await_args.kwargs
    assert request["uuid"] == send.await_args_list[0].kwargs["uuid"]
    assert (
        request["receive_id_type"] == "chat_id" and request["receive_id"] == "oc_test"
    )
    form = json.loads(request["content"])["body"]["elements"][1]
    assert form["elements"][0]["default_value"] == "2026-09-03 23:30"
    assert form["elements"][1]["name"] == "yield_kg"
    note = form["elements"][2]
    assert note["name"] == "remark" and note["required"] is False
    assert note["max_length"] == 255 and "备注" in note["label"]["content"]
    submit = form["elements"][-1]
    assert "备注将在群内显示" in submit["confirm"]["text"]["content"]
    assert submit["behaviors"][0]["value"]["yield_card"] == request["uuid"]
    await cards.deliver(state, "DR", "app", "mock", NOW, {})
    assert update.await_args.kwargs["message_id"] == "om_example"
    closed = json.loads(update.await_args.kwargs["content"])
    assert "提交人" not in str(closed)
    assert "放罐产量" not in str(closed["body"])
    assert state.deliveries[request["uuid"]].closed
    expiry = DUMP + timedelta(days=7)
    await cards.deliver(state, "DR", "app", "mock", expiry, {})
    assert state.deliveries
    await cards.deliver(state, "DR", "app", "mock", expiry + timedelta(seconds=1), {})
    assert not state.deliveries


async def test_reminders_follow_board_and_stop_on_desktop_entry(monkeypatch, gateway):
    send, update = gateway
    reply = AsyncMock(return_value=SimpleNamespace(ok=True))
    monkeypatch.setattr(cards, "reply_feishu_message", reply)
    monkeypatch.setattr(cards, "decrypt_secret", lambda _: "mock")
    row = SimpleNamespace(value=group().model_dump_json())
    monkeypatch.setattr(cards, "group_row", AsyncMock(return_value=row))
    monkeypatch.setattr(
        ws_client, "ensure_yield_listener", AsyncMock(return_value=True)
    )
    monkeypatch.setattr(cards.board, "get_line_halted_map", AsyncMock(return_value={}))
    monkeypatch.setattr(
        cards.board,
        "load_latest_archive",
        AsyncMock(return_value=SimpleNamespace(rows=_dr_rows())),
    )
    db = AsyncMock()
    db.add = Mock()
    actuals = []

    async def tick(now):
        db.scalars.side_effect = [[], actuals]
        await cards.process_product(db, "DR", now, set())

    await tick(DUMP)
    midnight = DUMP + timedelta(days=1)
    await tick(midnight)
    reply.assert_not_awaited()
    actuals.append(
        SimpleNamespace(
            batch_no="DR-2617", dumped_at=DUMP + timedelta(hours=1), yield_kg=None
        )
    )
    await tick(midnight + timedelta(minutes=1))
    reply.assert_not_awaited()
    actuals.clear()
    await tick(midnight + timedelta(minutes=2))
    await tick(midnight + timedelta(days=2))
    reply.assert_awaited_once()
    first = reply.await_args.kwargs
    assert first["message_id"] == "om_example" and first["msg_type"] == "text"
    assert "DR-2617" in first["content"] and "24 小时" in first["content"]
    later = midnight + timedelta(days=2, minutes=1)
    await tick(later)
    await tick(later + timedelta(minutes=1))
    assert reply.await_count == 2
    assert "72 小时" in reply.await_args.kwargs["content"]
    assert first["uuid"] != reply.await_args.kwargs["uuid"]
    send.assert_awaited_once()
    actuals.append(SimpleNamespace(batch_no="DR-2617", yield_kg=0))
    await tick(later + timedelta(minutes=2))
    update.assert_awaited_once()
    assert reply.await_count == 2


async def test_ty_uses_fa_layout_and_its_own_robot_and_group(monkeypatch, gateway):
    send, _ = gateway
    planned = datetime(2026, 8, 30, 10)
    rows = _mini_rows()
    rows[6][2] = rows[9][5] = "TY-26001"
    state = group(planned)
    state.config.default_time = None
    state.config.chat_id = "oc_ty"
    state.app = YieldApp(app_id="cli_other", encrypted_app_secret="other")
    row = SimpleNamespace(value=state.model_dump_json())
    monkeypatch.setattr(cards, "group_row", AsyncMock(return_value=row))
    monkeypatch.setattr(cards, "decrypt_secret", lambda value: value)
    listener = AsyncMock(return_value=True)
    monkeypatch.setattr(ws_client, "ensure_yield_listener", listener)
    monkeypatch.setattr(cards.board, "get_line_halted_map", AsyncMock(return_value={}))
    archive = AsyncMock(return_value=SimpleNamespace(rows=rows))
    monkeypatch.setattr(cards.board, "load_latest_archive", archive)
    auth = Mock(return_value=SimpleNamespace(get_token=AsyncMock(return_value="mock")))
    monkeypatch.setattr(cards, "FeishuAuth", auth)
    reply = AsyncMock(return_value=SimpleNamespace(ok=True))
    monkeypatch.setattr(cards, "reply_feishu_message", reply)
    db = AsyncMock()
    db.add = Mock()
    db.scalars.return_value = []
    active = {"cli_dr"}

    assert "TY" in cards.PRODUCTS
    await cards.process_product(db, "TY", planned - timedelta(seconds=1), active)
    send.assert_not_awaited()
    await cards.process_product(db, "TY", planned, active)
    archive.assert_awaited_with(db, "TY")
    listener.assert_awaited_with("cli_other", "other")
    assert active == {"cli_dr", "cli_other"}
    send.assert_awaited_once()
    assert send.await_args.kwargs["receive_id"] == "oc_ty"
    assert "TY-26001" in send.await_args.kwargs["content"]
    assert "L-色氨酸" in send.await_args.kwargs["content"]
    for count, hours in enumerate((24, 72), start=1):
        threshold = planned + timedelta(hours=2 + hours)
        await cards.process_product(db, "TY", threshold, active)
        assert reply.await_count == count - 1
        await cards.process_product(db, "TY", threshold + timedelta(minutes=1), active)
        assert reply.await_count == count
        assert reply.await_args.kwargs["message_id"] == "om_example"
        assert f"{hours} 小时" in reply.await_args.kwargs["content"]
    assert auth.call_count == 3
    assert all(call.args == ("cli_other", "other") for call in auth.call_args_list)


async def test_closed_or_removed_cards_do_not_get_reminders(monkeypatch, gateway):
    reply = AsyncMock()
    monkeypatch.setattr(cards, "reply_feishu_message", reply)
    pending = {"DR-2617": DUMP}
    for closed in (True, False):
        state = group()
        await cards.deliver(state, "DR", "app", "mock", NOW, pending)
        item = next(iter(state.deliveries.values()))
        item.closed = closed
        await cards.deliver(
            state,
            "DR",
            "app",
            "mock",
            NOW + timedelta(days=3),
            pending if closed else {},
            reminders={"DR-2617": 72},
        )
        assert item.closed
    reply.assert_not_awaited()


async def test_reminder_retry_and_closure_are_independent(monkeypatch, gateway):
    send, update = gateway
    state, pending = group(), {"DR-2617": DUMP}
    reply = AsyncMock(side_effect=TimeoutError())
    monkeypatch.setattr(cards, "reply_feishu_message", reply)

    async def tick(hours, due=pending):
        await cards.deliver(
            state,
            "DR",
            "app",
            "mock",
            NOW + timedelta(hours=hours),
            due,
            reminders={"DR-2617": hours},
        )

    await tick(24)
    reply.assert_not_awaited()
    for _ in range(4):
        await tick(24)
    assert reply.await_count == 3
    assert len({call.kwargs["uuid"] for call in reply.await_args_list}) == 1
    reply.side_effect = None
    reply.return_value = SimpleNamespace(ok=True)
    await tick(72)
    await tick(72)
    assert reply.await_count == 4
    await tick(72, {})
    update.assert_awaited_once()
    send.assert_awaited_once()


def test_fa_receipt_uses_plain_text_and_never_exposes_an_account_id():
    item = cards.Delivery(batch="FA-M0", planned_at=DUMP, app_id="app", closed=True)
    result = cards.card(
        "FA", "key", item, receipt=cards.YieldReceipt(yield_kg=1200, submitter=" ")
    )
    text = result["body"]["elements"][0]["text"]
    assert text["tag"] == "plain_text"
    assert "放罐产量  1,200.00 kg" in text["content"]
    assert "提交人  未设置姓名" in text["content"]
    assert "备注" not in text["content"]


@pytest.mark.parametrize("product", ["FA", "MC", "LV", "MV", "DR", "TY"])
def test_yield_receipt_shows_submitted_remark_as_plain_text(product):
    item = cards.Delivery(batch="B1", planned_at=DUMP, app_id="app", closed=True)
    remark = "交班复核\n<at id=all></at> **已核对**"
    result = cards.card(
        product,
        "key",
        item,
        receipt=cards.YieldReceipt(yield_kg=5, submitter="填报员", remark=remark),
    )
    text = result["body"]["elements"][0]["text"]
    assert text["tag"] == "plain_text"
    assert text["content"].endswith(f"\n备注  {remark}")


@pytest.mark.parametrize(
    ("amount", "display", "remark"),
    [
        ("12.30", "12.30", None),
        ("12345.67", "12,345.67", "  当班已复核  "),
        ("0", "0.00", "  "),
        ("1", "1.00", "注" * 255),
    ],
    ids=["legacy", "with-remark", "blank", "max-length"],
)
async def test_scheduler_and_verified_callback(
    monkeypatch, gateway, amount, display, remark
):
    send, _ = gateway
    state = group()
    if remark is not None:
        state.push_time = "23:40"
    row = SimpleNamespace(value=state.model_dump_json())
    db = AsyncMock()
    db.add = Mock()
    db.scalars.return_value = []
    db.scalar.return_value = None
    actor = SimpleNamespace(id=uuid4(), role="user", name="测试填报员")
    row_query = AsyncMock(
        side_effect=lambda db, product, lock: row if product == "DR" else None
    )
    monkeypatch.setattr(cards, "group_row", row_query)
    monkeypatch.setattr(cards, "decrypt_secret", lambda value: value)
    monkeypatch.setattr(cards, "beijing_now", lambda: NOW)
    monkeypatch.setattr(
        cards.board,
        "load_latest_archive",
        AsyncMock(return_value=SimpleNamespace(rows=_dr_rows())),
    )
    monkeypatch.setattr(cards.board, "get_line_halted_map", AsyncMock(return_value={}))
    monkeypatch.setattr(
        ws_client, "ensure_yield_listener", AsyncMock(return_value=True)
    )
    monkeypatch.setattr(ws_client, "prune_yield_listeners", AsyncMock())
    identity = AsyncMock(return_value=actor)
    monkeypatch.setattr(cards, "active_feishu_user_with_page_permission", identity)
    grant = SimpleNamespace(
        page_key=cards.OVERVIEW,
        permissions=["operate"],
        source="user",
        visible_sections=["DR"],
        data_scope=SimpleNamespace(scope_type="production_extraction"),
    )
    monkeypatch.setattr(
        cards.PagePermissionService, "effective_grants", AsyncMock(return_value=[grant])
    )
    existing = cards.FermentationBatchActual(
        product_code="DR", batch_no="DR-2617", remark="原台账备注", extract_kg=5
    )
    db.execute.return_value = Mock(scalar_one_or_none=Mock(return_value=existing))
    write = AsyncMock(wraps=cards.board.upsert_batch_actual)
    audit = AsyncMock()
    monkeypatch.setattr(cards.board, "upsert_batch_actual", write)
    monkeypatch.setattr(cards, "record_audit_log", audit)

    @asynccontextmanager
    async def session():
        yield db

    monkeypatch.setattr(cards, "async_session_factory", session)
    await cards.run_yield_cards()
    db.commit.assert_awaited_once()
    ws_client.prune_yield_listeners.assert_awaited_once_with({"app"})
    key = send.await_args.kwargs["uuid"]
    sent = GroupState.model_validate_json(row.value)
    assert sent.deliveries[key].planned_at == DUMP
    if remark is not None:
        sent.enabled_at = NOW
        sent.push_time = "23:55"
        sent.config.revision = uuid4()
        row.value = sent.model_dump_json()
    form = {"dumped_at": "2026-09-03 23:42", "yield_kg": "12.30"}
    event = {
        "context": {"open_chat_id": "oc_wrong", "open_message_id": "om_example"},
        "operator": {"union_id": "actor"},
        "action": {"value": {"product": "DR", "yield_card": key}, "form_value": form},
    }
    envelope = {"header": {"app_id": "app"}, "event": event}
    listener = ws_client._AppListener("app", set())
    assert (await cards.handle_callback("wrong", envelope))["toast"]["type"] == "error"
    assert (await listener.card_action(envelope))["toast"]["type"] == "error"
    identity.assert_not_awaited()
    event["context"]["open_chat_id"] = "oc_test"
    original = row.value
    row.value = group().model_dump_json(exclude={"app"})
    assert "已失效" in (await listener.card_action(envelope))["toast"]["content"]
    previous = GroupState.model_validate_json(original)
    previous.app = YieldApp(app_id="other", encrypted_app_secret="mock")
    row.value = previous.model_dump_json()
    assert "已失效" in (await listener.card_action(envelope))["toast"]["content"]
    identity.assert_not_awaited()
    row.value = original
    assert "权限" in (await listener.card_action(envelope))["toast"]["content"]
    grant.data_scope.scope_type = "production_fermentation"
    for invalid in ("-1", "2.431", "NaN"):
        form["yield_kg"] = invalid
        assert "非负" in (await listener.card_action(envelope))["toast"]["content"]
    form["yield_kg"] = amount
    form["submitter"] = "表单伪造姓名"
    form["remark"] = "注" * 256
    assert "255" in (await listener.card_action(envelope))["toast"]["content"]
    form["remark"] = "无效\x00备注"
    assert "无效字符" in (await listener.card_action(envelope))["toast"]["content"]
    audit.assert_not_awaited()
    if remark is None:
        del form["remark"]
    else:
        form["remark"] = remark
    db.scalars.side_effect = [[], [SimpleNamespace(batch_no="DR-2617", yield_kg=0)]]
    assert "已失效" in (await listener.card_action(envelope))["toast"]["content"]
    db.scalars.side_effect = None
    db.scalar.return_value = SimpleNamespace(yield_kg=0)
    assert "已失效" in (await listener.card_action(envelope))["toast"]["content"]
    db.scalar.return_value = existing
    write.assert_not_awaited()
    reply = await listener.card_action(envelope)
    assert reply["toast"]["type"] == "success"
    receipt = reply["card"]["data"]
    assert "产量已录入" in receipt["header"]["title"]["content"]
    elements = receipt["body"]["elements"]
    assert not any(element["tag"] == "form" for element in elements)
    text = elements[0]["text"]["content"]
    assert "DR-2617" in text and "2026-09-03 23:30" in text
    assert f"放罐产量  {display} kg" in text
    assert "提交人  测试填报员" in text
    assert "表单伪造姓名" not in str(receipt)
    assert str(actor.id) not in str(receipt)
    assert write.await_args.kwargs["yield_kg"] == float(amount)
    assert write.await_args.kwargs["created_by"] == actor.id
    fields = {"dump_date", "dumped_at", "yield_kg"}
    submitted = (remark or "").strip()
    if submitted:
        fields.add("remark")
    assert write.await_args.kwargs["provided_fields"] == fields
    actual = cards.board.serialize_batch_actual(existing)
    assert actual["remark"] == (submitted or "原台账备注")
    assert actual["yield_kg"] == float(amount)
    assert actual["extract_kg"] == 5
    assert "原台账备注" not in str(receipt)
    if submitted:
        assert text.endswith(f"\n备注  {submitted}")
    else:
        assert "备注" not in text
    assert audit.await_args.kwargs["user_id"] == actor.id
    assert (await listener.card_action(envelope))["toast"]["type"] == "error"
    write.assert_awaited_once()


@pytest.mark.parametrize("environment", ["development", "production"])
async def test_trial_uses_latest_schedule_and_never_saves_production(
    monkeypatch, gateway, environment
):
    send, _ = gateway
    state = group()
    state.enabled_at = NOW
    state.push_time = "23:59"
    row = SimpleNamespace(value=state.model_dump_json())
    db = AsyncMock()
    db.add = Mock()
    db.scalar.return_value = None
    db.scalars.return_value = []
    env = SimpleNamespace(
        APP_ENV=environment, YIELD_TEST_APP_ID="app", YIELD_TEST_CHAT_ID="oc_test"
    )
    monkeypatch.setattr(cards, "get_settings", lambda: env)
    monkeypatch.setattr("app.modules.production.yield_group.get_settings", lambda: env)
    monkeypatch.setattr(cards, "group_row", AsyncMock(return_value=row))
    monkeypatch.setattr(cards, "decrypt_secret", lambda value: value)
    monkeypatch.setattr(cards, "beijing_now", lambda: NOW + timedelta(days=2))
    monkeypatch.setattr(
        cards.board,
        "load_latest_archive",
        AsyncMock(return_value=SimpleNamespace(rows=_dr_rows())),
    )
    monkeypatch.setattr(cards.board, "get_line_halted_map", AsyncMock(return_value={}))
    cache = {}

    async def put(k, v, **options):
        if options.get("xx"):
            assert options["keepttl"] and k in cache
        else:
            assert options["ex"] == 86400 and options["nx"]
        cache[k] = v
        return True

    monkeypatch.setattr(
        cards,
        "redis_client",
        SimpleNamespace(get=AsyncMock(side_effect=cache.get), set=put),
    )
    mock_user = AsyncMock(return_value=None)
    monkeypatch.setattr(cards, "active_feishu_user_with_page_permission", mock_user)
    save = AsyncMock()
    monkeypatch.setattr(cards.board, "upsert_batch_actual", save)
    req = uuid4()
    kwargs = {"revision": state.config.revision, "request_id": req}
    with pytest.raises(ValueError):
        await cards.send_trial(db, "DR", revision=uuid4(), request_id=req)
    send.assert_not_awaited()
    delivery = await cards.send_trial(db, "DR", **kwargs)
    assert delivery.batch == "DR-2617"
    assert await cards.send_trial(db, "DR", **kwargs) == delivery
    send.assert_awaited_once()
    payload = json.loads(send.await_args.kwargs["content"])
    assert "模拟测试" in payload["header"]["title"]["content"]
    assert payload["header"]["template"] == "orange"
    assert send.await_args.kwargs["receive_id"] == "oc_test"
    assert "群内" in str(payload) and "24 小时" in str(payload)
    button = payload["body"]["elements"][1]["elements"][-1]
    assert button["text"]["content"] == "提交测试" and "confirm" in button
    value = button["behaviors"][0]["value"]
    event = cards._Event.model_validate(
        {
            "context": {"open_chat_id": "oc_test", "open_message_id": "om_unrelated"},
            "operator": {"union_id": "operator"},
            "action": {
                "value": value,
                "form_value": {"dumped_at": "2026-09-03 23:30", "yield_kg": "123.45"},
            },
        }
    )
    assert (await cards.submit(db, "app", event))["toast"]["type"] == "error"
    mock_user.assert_not_awaited()
    event.context.open_message_id = delivery.message_id
    assert "权限" in (await cards.submit(db, "app", event))["toast"]["content"]
    actor = SimpleNamespace(id=uuid4(), name="测试操作员", role="admin")
    mock_user.return_value = actor
    event.context.open_chat_id = "oc_wrong"
    assert (await cards.submit(db, "app", event))["toast"]["type"] == "error"
    event.context.open_chat_id = "oc_test"
    assert (await cards.submit(db, "other", event))["toast"]["type"] == "error"
    event.action.value.yield_card = req.hex
    assert (await cards.submit(db, "app", event))["toast"]["type"] == "error"
    event.action.value.yield_card = value["yield_card"]
    event.action.form_value["yield_kg"] = "-1"
    assert "非负产量" in (await cards.submit(db, "app", event))["toast"]["content"]
    event.action.form_value["yield_kg"] = "123.45"
    event.action.form_value["remark"] = "试填备注"
    event.action.form_value["submitter"] = "伪造姓名"
    newer = state.model_copy(deep=True)
    newer.config.revision = uuid4()
    row.value = newer.model_dump_json()
    assert "失效" in (await cards.submit(db, "app", event))["toast"]["content"]
    row.value = state.model_dump_json()
    monkeypatch.setattr(cards, "beijing_now", lambda: NOW + timedelta(days=3))
    assert "失效" in (await cards.submit(db, "app", event))["toast"]["content"]
    monkeypatch.setattr(cards, "beijing_now", lambda: NOW + timedelta(days=2))
    result = await cards.submit(db, "app", event)
    assert "测试提交成功" in result["toast"]["content"]
    receipt = result["card"]["data"]
    assert receipt["header"]["template"] == "orange"
    assert "【模拟测试】" in receipt["header"]["title"]["content"]
    assert len(receipt["body"]["elements"]) == 1
    details = receipt["body"]["elements"][0]["text"]["content"]
    assert "未写入正式产量" in details and "伪造姓名" not in details
    assert "提交人  测试操作员" in details and "测试产量  123.45 kg" in details
    assert "提交时间  2026-09-05 23:42" in details and "备注  试填备注" in details
    assert "123.45" not in str(cache) and "试填备注" not in str(cache)
    assert (await cards.submit(db, "app", event))["toast"]["type"] == "error"
    assert row.value == state.model_dump_json()
    events = [call.args[0] for call in db.add.call_args_list]
    assert [event.kind for event in events] == ["模拟试发", "模拟提交"]
    assert events[-1].actor == actor.name and events[-1].created_by == actor.id
    assert all(e.environment == environment for e in events)
    save.assert_not_awaited()
    db.commit.assert_awaited_once()


async def test_trial_expiring_during_submission_rolls_back_event(monkeypatch):
    state = group()
    row = SimpleNamespace(value=state.model_dump_json())
    db = AsyncMock()
    db.add = Mock()
    db.scalar.return_value = None
    monkeypatch.setattr(cards, "beijing_now", lambda: NOW)
    monkeypatch.setattr(cards, "group_row", AsyncMock(return_value=row))
    monkeypatch.setattr(
        cards, "get_settings", lambda: SimpleNamespace(APP_ENV="production")
    )
    monkeypatch.setattr(
        cards,
        "active_feishu_user_with_page_permission",
        AsyncMock(return_value=SimpleNamespace(id=uuid4(), name="甲班", role="admin")),
    )
    item = cards.Delivery(
        batch="DR-2617", planned_at=DUMP, sent_at=DUMP, app_id="app", message_id="om"
    )
    cache = SimpleNamespace(
        get=AsyncMock(return_value=item.model_dump_json()),
        set=AsyncMock(return_value=False),
    )
    monkeypatch.setattr(cards, "redis_client", cache)
    pending = AsyncMock(return_value={})
    monkeypatch.setattr(cards, "_trial_batches", pending)
    event = cards._Event.model_validate(
        {
            "context": {"open_chat_id": "oc_test", "open_message_id": "om"},
            "operator": {"union_id": "test"},
            "action": {
                "value": {"yield_card": "trial_" + uuid4().hex, "product": "DR"},
                "form_value": {
                    "yield_kg": "0",
                    "dumped_at": DUMP.strftime(cards.FORMAT),
                },
            },
        }
    )
    assert "失效" in (await cards.submit(db, "app", event))["toast"]["content"]
    cache.set.assert_not_awaited()
    pending.return_value = {item.batch: DUMP}
    assert "失效" in (await cards.submit(db, "app", event))["toast"]["content"]
    cache.set.assert_awaited_once()
    db.rollback.assert_awaited_once()
    db.commit.assert_not_awaited()
    assert row.value == state.model_dump_json()


async def test_listener_reuse_and_shutdown(monkeypatch):
    conn = Mock(connected=True, running=True, aclose=AsyncMock())
    monkeypatch.setattr(ws_client, "FeishuWsClient", Mock(return_value=conn))
    monkeypatch.setattr(ws_client, "_yield_listeners", {})
    assert await ws_client.ensure_yield_listener("app", "demo")
    assert await ws_client.ensure_yield_listener("app", "demo")
    conn.start.assert_called_once()
    assert await ws_client.ensure_yield_listener("app", "rotated")
    assert conn.start.call_count == 2
    await ws_client.prune_yield_listeners(set())
    assert conn.aclose.await_count == 2


async def test_disabled_and_missing_app_do_not_dispatch(monkeypatch, gateway):
    monkeypatch.setattr(
        cards, "get_settings", lambda: SimpleNamespace(APP_ENV="development")
    )
    state = group()
    state.config.chat_id = ""
    row = SimpleNamespace(value=state.model_dump_json())
    monkeypatch.setattr(cards, "group_row", AsyncMock(return_value=row))
    listener = AsyncMock()
    monkeypatch.setattr(ws_client, "ensure_yield_listener", listener)
    await cards.process_product(AsyncMock(), "DR", NOW, set())
    # 旧版配置只有群号，不能回退到排产应用。
    row.value = group().model_dump_json(exclude={"app"})
    await cards.process_product(AsyncMock(), "DR", NOW, set())
    listener.assert_not_awaited()
    with pytest.raises(ValueError, match="应用"):
        await cards.send_trial(AsyncMock(), "DR", revision=uuid4(), request_id=uuid4())
    gateway[0].assert_not_awaited()


async def test_delivery_attempts_bounded_and_reuses_shared_listener(
    monkeypatch, gateway
):
    send, _ = gateway
    send.return_value = SimpleNamespace(ok=False, code=400)
    state = group()
    for _ in range(5):
        await cards.deliver(state, "DR", "app", "mock", NOW, {"DR-2617": DUMP})
    assert send.await_count == 3
    assert not next(iter(state.deliveries.values())).message_id
    shared = SimpleNamespace(app_id="app", connection=Mock(connected=True))
    monkeypatch.setattr(ws_client, "_listeners", [shared])
    assert await ws_client.ensure_yield_listener("app", "demo")
    assert not ws_client._yield_listeners


async def test_concurrent_pc_record_protected():
    db = AsyncMock()
    db.add = Mock()
    db.execute.return_value = Mock(
        scalar_one_or_none=Mock(return_value=SimpleNamespace(yield_kg=0))
    )
    with pytest.raises(cards.board.YieldAlreadyRecordedError):
        await cards.board.upsert_batch_actual(
            db, batch_no="DR-2617", yield_kg=1, only_if_unrecorded=True
        )
    db.commit.assert_not_awaited()
