from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from json import loads
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.database import get_db
from app.main import app
from app.modules.energy import entry_cards, ledger_notifications
from app.modules.energy.entry_card_schedule import (
    EntryCardPlan,
    EntryCardRun,
    due_entry_card,
    queue_daily_entry_cards,
)
from app.modules.energy.ledger_entry import write_entries
from app.modules.energy.ledger_models import (
    EnergyBotConfig,
    EnergyLedgerRevision,
    EnergyMeterPoint,
    EnergyNotificationRun,
    EnergyReading,
)
from app.modules.energy.ledger_schemas import (
    BotDefinition,
    DirectReadingItem,
    DirectReadingValue,
    DirectReadingWrite,
    EntryCardSettings,
    MeterDefinition,
    NotificationResponse,
)
from app.modules.energy.ledger_service import EnergyLedgerService
from app.platform.identity.deps import get_current_user
from app.platform.identity.models import User
from app.platform.integrations.feishu.im import FeishuMessageSendResult

BOT = BotDefinition(app_id="cli_test", enabled=True, base_url="https://energy.test")
ENERGY_API = "/api/v1/energy"
READING_DAY = date(2026, 3, 3)
FEISHU_USER = "employee-test"


@pytest.fixture
async def card_client(db_session):
    def employee(name, feishu_id, role="admin"):
        return User(
            id=uuid4(),
            username=f"entry-card-{uuid4().hex}",
            name=name,
            role=role,
            status="active",
            auth_source="local",
            feishu_user_id=feishu_id,
        )

    manager = employee("能源管理员", FEISHU_USER)
    other = employee("读数接收人", "second-employee")
    unprivileged = employee("无权限用户", "unprivileged-employee", role="user")
    db_session.add_all([manager, other, unprivileged])
    bot = EnergyBotConfig(
        name="default",
        definition=BOT.model_dump(mode="json"),
        encrypted_secret="mock-encrypted-secret",
    )
    meter = MeterDefinition(
        code=f"entry_card_{uuid4().hex}",
        name="车间电表",
        category="electricity",
        reading_type="direct",
        quantity_kind="electricity",
        area="车间",
        unit="kWh",
        source_sheet="电量",
        source_column=3,
        active_from=READING_DAY,
    )
    point = EnergyMeterPoint(code=meter.code, definition=meter.model_dump(mode="json"))
    db_session.add_all([bot, point])
    await db_session.flush()

    async def user():
        return manager

    async def database():
        yield db_session

    app.dependency_overrides[get_current_user] = user
    app.dependency_overrides[get_db] = database
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers={"X-Dazah-Page-Key": "energy:settings"},
        ) as client:
            yield client, manager, other, unprivileged, point, bot
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_db, None)


def _settings(*recipients):
    return {
        "version": 0,
        "schedules": [
            {
                "dataset": dataset,
                "recipient_id": str(recipient.id),
                "send_time": clock,
                "previous_day": previous_day,
            }
            for dataset, recipient, clock, previous_day in recipients
        ],
    }


@pytest.mark.asyncio
async def test_settings_routes_validate_grants_and_avoid_duplicate_daily_deliveries(
    card_client, db_session
):
    client, manager, other, unprivileged, _, _ = card_client
    settings_url = ENERGY_API + "/entry-card-settings"
    response = await client.get(settings_url)
    assert response.status_code == 200
    options = EntryCardSettings.model_validate(response.json()["data"])
    assert options.version == 0
    assert manager.id in {person.id for person in options.people}
    assert "feishu_user_id" not in response.text
    denied = await client.put(
        settings_url,
        json=_settings(("电量", manager, "08:00", False)),
        headers={"X-Dazah-Page-Key": "energy:entry"},
    )
    assert denied.status_code == 403
    bad = await client.put(
        settings_url, json=_settings(("电量", unprivileged, "08:00", False))
    )
    assert bad.status_code == 422
    assert bad.json()["detail"]["error_code"] == "ENERGY_ENTRY_CARD_RECIPIENT_INVALID"
    payload = _settings(
        ("电量", manager, "08:00", True),
        ("蒸汽码", other, "11:00", False),
    )
    response = await client.put(settings_url, json=payload)
    assert response.status_code == 200, response.text
    saved = EntryCardSettings.model_validate(response.json()["data"])
    assert saved.version == 1
    assert [(row.dataset, row.recipient_id) for row in saved.schedules] == [
        ("电量", manager.id),
        ("蒸汽码", other.id),
    ]
    stale = await client.put(settings_url, json=payload)
    assert stale.status_code == 409
    assert stale.json()["detail"]["error_code"] == "ENERGY_ENTRY_CARD_SETTINGS_CHANGED"

    tomorrow_0900 = datetime.now(UTC).replace(hour=1, minute=0) + timedelta(days=1)
    for hours in (0, 0, 3, 3):
        await queue_daily_entry_cards(
            db_session, tomorrow_0900 + timedelta(hours=hours)
        )
    runs = (
        await db_session.scalars(
            select(EnergyNotificationRun).where(
                EnergyNotificationRun.definition["target"].astext.in_(
                    [str(manager.id), str(other.id)]
                )
            )
        )
    ).all()
    parsed = [EntryCardRun.model_validate(row.definition) for row in runs]
    data = {item.dataset: item for item in parsed}
    assert len(runs) == 2
    assert data["电量"].target == manager.id
    assert data["电量"].reading_date == tomorrow_0900.date() - timedelta(days=1)
    assert data["蒸汽码"].target == other.id
    assert data["蒸汽码"].reading_date == tomorrow_0900.date()


@pytest.mark.asyncio
@pytest.mark.parametrize("stale", [False, True])
async def test_card_submission_rechecks_identity_and_uses_original_sheet_write(
    card_client, db_session, monkeypatch, stale
):
    client, manager, _, _, point, bot = card_client
    response = await client.put(
        ENERGY_API + "/entry-card-settings",
        json=_settings(("电量", manager, None, False)),
    )
    assert response.status_code == 200
    send_url = ENERGY_API + "/entry-card-sends"
    body = {"dataset": "电量", "reading_date": str(READING_DAY)}
    bot.definition = BotDefinition().model_dump(mode="json")
    response = await client.post(send_url, json=body)
    assert response.status_code == 409
    assert response.json()["detail"]["error_code"] == "ENERGY_ENTRY_CARD_BOT_DISABLED"
    bot.definition = BOT.model_dump(mode="json")
    await db_session.flush()
    response = await client.post(send_url, json=body)
    assert response.status_code == 200, response.text
    queued = NotificationResponse.model_validate(response.json()["data"])
    assert queued.is_entry_card and queued.status == "pending"
    assert queued.recipient_name == manager.name
    run = await db_session.get(EnergyNotificationRun, queued.id)
    assert run is not None

    sender = AsyncMock(
        return_value=FeishuMessageSendResult(ok=True, code=0, message_id="om_test")
    )
    update_card = AsyncMock(return_value=FeishuMessageSendResult(ok=True, code=0))
    monkeypatch.setattr(ledger_notifications, "send_feishu_message", sender)
    monkeypatch.setattr(
        ledger_notifications.FeishuAuth,
        "get_tenant_access_token",
        AsyncMock(return_value="mock-token"),
    )
    monkeypatch.setattr(entry_cards, "update_feishu_message", update_card)
    await ledger_notifications.deliver_notifications(db_session, datetime.now(UTC))
    assert run.status == "sent"
    assert sender.call_args.kwargs["receive_id"] == FEISHU_USER
    assert sender.call_args.kwargs["receive_id_type"] == "user_id"
    content = loads(sender.call_args.kwargs["content"])
    assert content["header"]["title"]["content"] == "电量填报"
    form = content["body"]["elements"][1]["elements"]
    field_name = "meter_1"
    assert form[0]["name"] == field_name
    callback_value = form[-1]["behaviors"][0]["value"]

    @asynccontextmanager
    async def callback_session():
        yield db_session

    monkeypatch.setattr(entry_cards, "async_session_factory", callback_session)
    monkeypatch.setattr(db_session, "commit", AsyncMock(side_effect=db_session.flush))
    values = {field_name: "13.5"}
    event = {
        "header": {"app_id": BOT.app_id},
        "event": {
            "context": {"open_message_id": "om_test"},
            "action": {"value": callback_value, "form_value": values},
            "operator": {"user_id": "different-employee"},
        },
    }
    result = await entry_cards.handle_entry_card_action(event)
    assert result["toast"]["type"] == "error"
    assert run.status == "sent"
    event["event"]["operator"]["user_id"] = FEISHU_USER
    values[str(uuid4())] = "5"
    result = await entry_cards.handle_entry_card_action(event)
    assert result["toast"]["type"] == "error"
    event["event"]["action"]["form_value"] = {field_name: "13.5"}
    result = await entry_cards.handle_entry_card_action(event)
    assert result["toast"]["type"] == "success"
    assert (await entry_cards.handle_entry_card_action(event))["toast"][
        "type"
    ] == "info"
    if stale:
        await write_entries(
            EnergyLedgerService(db_session, manager),
            DirectReadingWrite(
                dataset="电量",
                reading_date=READING_DAY,
                values=[
                    DirectReadingValue(point_id=point.id, version=0, value=Decimal(7))
                ],
            ),
            source="test_platform",
        )
    await entry_cards.apply_entry_card_submissions(db_session, BOT)
    reading = await db_session.scalar(
        select(EnergyReading).where(EnergyReading.point_id == point.id)
    )
    assert reading is not None
    assert reading.value == Decimal(7 if stale else "13.5")
    assert reading.source == ("test_platform" if stale else "feishu")
    assert reading.updated_by == manager.id
    history = await db_session.scalar(
        select(EnergyLedgerRevision).where(EnergyLedgerRevision.entity_id == reading.id)
    )
    assert history is not None and history.created_by == manager.id
    assert run.status == ("submission_failed" if stale else "completed")
    assert EntryCardRun.model_validate(run.definition).values == []
    await ledger_notifications.deliver_notifications(db_session, datetime.now(UTC))
    assert update_card.call_args.kwargs["message_id"] == "om_test"
    receipt = update_card.call_args.kwargs["content"]
    assert ("数据已被修改" if stale else "已保存到能源台账") in receipt
    assert '"tag":"form"' not in receipt


def test_schedule_uses_shanghai_date_and_waits_until_next_day_after_late_save():
    now = datetime(2026, 4, 1, 16, 5, tzinfo=UTC)
    plan = EntryCardPlan(
        dataset="空气码",
        recipient_id=uuid4(),
        send_time="00:01",
        previous_day=True,
        active_since=now,
    )
    assert due_entry_card(plan, now) is None
    run = due_entry_card(plan, now + timedelta(days=1))
    assert run is not None and run.reading_date == date(2026, 4, 2)


def test_card_excludes_existing_values_and_links_to_original_sheet_for_large_forms():
    item = DirectReadingItem(
        point_id=uuid4(), name="表码", precision=2, unit="吨", value=Decimal(4)
    )
    run_id = uuid4()
    data = EntryCardRun(
        dataset="蒸汽码", reading_date=READING_DAY, target=uuid4(), dispatch="daily"
    )
    content, fields = entry_cards.entry_card_content(
        run_id,
        data,
        BOT,
        [item, item.model_copy(update={"point_id": uuid4(), "value": None})],
    )
    assert '"name":"meter_1"' not in content
    assert item.point_id not in {field.point_id for field in fields.values()}
    large = [
        item.model_copy(update={"point_id": uuid4(), "value": None}) for _ in range(197)
    ]
    content, fields = entry_cards.entry_card_content(run_id, data, BOT, large)
    elements = loads(content)["body"]["elements"]
    assert not fields and all(row["tag"] != "form" for row in elements)
    assert elements[-1]["behaviors"][0]["default_url"].endswith(
        "date=2026-03-03&source=feishu-entry-card"
    )
