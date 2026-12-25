import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from json import dumps, loads
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import (
    ASGITransport,
    AsyncClient,
    ConnectTimeout,
    HTTPStatusError,
    ReadTimeout,
    Request,
    Response,
)
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.api.router import api_router
from app.core.database import get_db
from app.main import app
from app.modules.energy import entry_cards, ledger_api, ledger_notifications, scheduler
from app.modules.energy.entry_card_schedule import (
    SHANGHAI,
    EntryCardField,
    EntryCardPlan,
    EntryCardRun,
    due_entry_cards,
    queue_daily_entry_cards,
)
from app.modules.energy.entry_card_signals import EntryCardStage, wake_entry_card_stage
from app.modules.energy.ledger_entry import write_entries
from app.modules.energy.ledger_models import (
    EnergyBotConfig,
    EnergyLedgerRevision,
    EnergyMeterPoint,
    EnergyNotificationRun,
    EnergyReading,
    EnergyUsageFact,
)
from app.modules.energy.ledger_schemas import (
    BotDefinition,
    BotResponse,
    DirectReadingItem,
    DirectReadingResponse,
    DirectReadingValue,
    DirectReadingWrite,
    EntryCardSendResponse,
    EntryCardSettings,
    ImportResponse,
    MeterDefinition,
    NotificationResponse,
    WorkbookReport,
)
from app.modules.energy.ledger_service import EnergyLedgerService
from app.modules.energy.ledger_workbook import EnergyWorkbookService
from app.platform.audit.models import AuditLog
from app.platform.identity.deps import get_current_user
from app.platform.identity.models import User, UserPageGrant
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.schemas import EffectivePageGrantOut, PageDataScopeInput
from app.platform.integrations.feishu.im import FeishuMessageSendResult

BOT = BotDefinition(app_id="cli_test", enabled=True, base_url="https://energy.test")
ENERGY_API = "/api/v1/energy"


@pytest.mark.asyncio
async def test_energy_actions_require_their_own_page_and_grant(monkeypatch):
    actor = SimpleNamespace(id=uuid4(), role="user")
    db = SimpleNamespace(scalars=AsyncMock(return_value=SimpleNamespace(all=list)))
    test_app = FastAPI()
    test_app.include_router(api_router, prefix="/api/v1")
    test_app.dependency_overrides.update(
        {get_db: lambda: db, get_current_user: lambda: actor}
    )
    scope = PageDataScopeInput(scope_type="not_applicable")
    settings = EffectivePageGrantOut(
        page_key="energy:settings",
        module_code="energy",
        data_scope=scope,
        permissions=["access", "query"],
        source="user",
    )
    reports = EffectivePageGrantOut(
        page_key="energy:reports",
        module_code="energy",
        data_scope=scope,
        permissions=["access", "query"],
        source="user",
    )
    monkeypatch.setattr(
        PagePermissionService,
        "effective_grants",
        AsyncMock(return_value=[settings, reports]),
    )
    bot = BotResponse(definition=BOT, secret_configured=True)
    monkeypatch.setattr(ledger_api, "read_bot", AsyncMock(return_value=bot))
    monkeypatch.setattr(
        ledger_api,
        "read_entry_card_settings",
        AsyncMock(return_value=EntryCardSettings(version=0, schedules=[], people=[])),
    )
    save_bot = AsyncMock(return_value=bot)
    monkeypatch.setattr(ledger_api, "save_bot", save_bot)
    monkeypatch.setattr(
        "app.modules.energy.ledger_repository.EnergyLedgerRepository.serialize_write",
        AsyncMock(),
    )
    report = AsyncMock(
        return_value=WorkbookReport(
            year=2026,
            month=7,
            dataset="电量",
            rows=[],
            columns=[],
            available_count=0,
            expected_count=0,
        )
    )
    monkeypatch.setattr(EnergyWorkbookService, "report", report)
    settings_headers = {"X-Dazah-Page-Path": "/energy/settings"}
    report_headers = {"X-Dazah-Page-Path": "/energy/reports"}
    export_path = f"{ENERGY_API}/reporting/workbook/export"
    export_params = {"year": 2026, "month": 7, "dataset": "电量"}
    bot_payload = {"version": 0, "definition": BOT.model_dump(mode="json")}
    batch_id = uuid4()
    import_path = f"{ENERGY_API}/imports/{batch_id}/confirm"
    import_payload = {"reason": "补录台账"}
    preview_result = ImportResponse(id=batch_id, status="preview", payload={})
    import_result = ImportResponse(id=batch_id, status="imported", payload={})
    preview_import = AsyncMock(return_value=preview_result)
    confirm_import = AsyncMock(return_value=import_result)
    monkeypatch.setattr(ledger_api, "preview_import", preview_import)
    monkeypatch.setattr(ledger_api, "confirm_import", confirm_import)
    readings = DirectReadingResponse(reading_date=READING_DAY, dataset="电量", items=[])
    write_readings = AsyncMock(return_value=readings)
    monkeypatch.setattr("app.modules.energy.ledger_entry.write_entries", write_readings)
    input_url = f"{ENERGY_API}/input-readings"
    input_body = {
        "reading_date": str(READING_DAY),
        "dataset": "电量",
        "values": [{"point_id": str(uuid4()), "version": 0, "value": "1"}],
    }

    async with AsyncClient(
        transport=ASGITransport(app=test_app), base_url="http://test"
    ) as client:
        response = await client.get(
            f"{ENERGY_API}/bot-config", headers=settings_headers
        )
        assert response.status_code == 200
        assert response.json()["data"] == bot.model_dump(mode="json")
        cards = await client.get(
            f"{ENERGY_API}/entry-card-settings", headers=settings_headers
        )
        assert cards.status_code == 200 and cards.json()["data"]["schedules"] == []
        runs = await client.get(
            f"{ENERGY_API}/notification-runs", headers=settings_headers
        )
        assert runs.status_code == 200 and runs.json()["data"] == []
        assert (
            await client.get(f"{ENERGY_API}/data-quality", headers=settings_headers)
        ).status_code == 404
        denied = await client.put(input_url, json=input_body, headers=report_headers)
        assert denied.status_code == 403
        write_readings.assert_not_awaited()

        settings.permissions.append("operate")
        reports.permissions.append("operate")
        denied = await client.put(input_url, json=input_body, headers=settings_headers)
        assert denied.status_code == 403
        retired = await client.put(
            input_url, json=input_body, headers={"X-Dazah-Page-Key": "energy:entry"}
        )
        assert retired.status_code == 403
        write_readings.assert_not_awaited()
        saved = await client.put(input_url, json=input_body, headers=report_headers)
        assert saved.status_code == 200
        assert saved.json()["data"] == readings.model_dump(mode="json")
        write_readings.assert_awaited_once()
        for method, path, body in (
            ("PUT", "/bot-config", bot_payload),
            ("PUT", "/entry-card-settings", {"version": 0, "schedules": []}),
            (
                "POST",
                "/entry-card-sends",
                {"dataset": "电量", "reading_date": "2026-07-01"},
            ),
            ("POST", f"/notification-runs/{uuid4()}/retry", None),
        ):
            denied = await client.request(
                method, f"{ENERGY_API}{path}", json=body, headers=settings_headers
            )
            assert denied.status_code == 403 and "高风险" in denied.json()["detail"]
        assert (
            await client.get(export_path, params=export_params, headers=report_headers)
        ).status_code == 403
        save_bot.assert_not_awaited()
        confirm_import.assert_not_awaited()
        report.assert_not_awaited()

        settings.sensitive_actions.append("sync_config")
        response = await client.put(
            f"{ENERGY_API}/bot-config", json=bot_payload, headers=settings_headers
        )
        assert response.status_code == 200
        assert response.json()["data"] == bot.model_dump(mode="json")
        save_bot.assert_awaited_once()
        import_requests = (
            (
                f"{ENERGY_API}/imports/preview",
                {
                    "params": {"year": 2026},
                    "files": {
                        "file": ("energy.xlsx", b"workbook", "application/octet-stream")
                    },
                },
                preview_result,
            ),
            (import_path, {"json": import_payload}, import_result),
        )
        settings.sensitive_actions.append("bulk_import")
        for path, request, _ in import_requests:
            denied = await client.post(path, headers=settings_headers, **request)
            assert denied.status_code == 403
            denied = await client.post(path, headers=report_headers, **request)
            assert denied.status_code == 403 and "高风险" in denied.json()["detail"]
        preview_import.assert_not_awaited()
        confirm_import.assert_not_awaited()
        reports.sensitive_actions.append("bulk_import")
        for path, request, result in import_requests:
            accepted = await client.post(path, headers=report_headers, **request)
            assert accepted.status_code == 200
            assert accepted.json()["data"] == result.model_dump(mode="json")
        preview_import.assert_awaited_once()
        confirm_import.assert_awaited_once()
        reports.sensitive_actions.append("sensitive_export")
        assert (
            await client.get(
                export_path, params=export_params, headers=settings_headers
            )
        ).status_code == 403
        exported = await client.get(
            export_path, params=export_params, headers=report_headers
        )
        assert exported.status_code == 200
        assert (
            exported.headers["content-disposition"]
            == 'attachment; filename="energy-workbook-2026-07.xlsx"'
        )
        report.assert_awaited_once_with(2026, 7, "电量")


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
    other = employee("读数接收人", "second-employee", role="user")
    unbound = employee("未绑定飞书", None, role="user")
    db_session.add_all([manager, other, unbound])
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
            yield client, manager, other, unbound, point, bot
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
@pytest.mark.parametrize("later_edit", [False, True])
async def test_notification_history_uses_send_evidence_and_original_reading_revisions(
    card_client, db_session, later_edit
):
    client, manager, other, _, point, _ = card_client
    queued = datetime(2026, 3, 4, 0, 0, 2, tzinfo=UTC)
    sent = queued + timedelta(minutes=2)
    saved = queued + timedelta(minutes=9)
    submitted = saved + timedelta(seconds=3)
    receipt = queued + timedelta(minutes=15)
    run_data = EntryCardRun(
        dataset="电量",
        reading_date=READING_DAY,
        target=manager.id,
        dispatch="manual",
        fields={"first": EntryCardField(point_id=point.id, version=0)},
    )

    def add_run(status, updated_at, **definition):
        run_id = uuid4()
        run = EnergyNotificationRun(
            id=run_id,
            task_id=run_id,
            delivery_key=f"history:{run_id}",
            status=status,
            message_id=f"om_{run_id.hex}",
            attempts=1,
            definition={**run_data.model_dump(mode="json"), **definition},
            created_at=queued,
            updated_at=updated_at,
        )
        db_session.add(run)
        return run_id

    reading_id = uuid4()
    db_session.add(
        EnergyReading(
            id=reading_id,
            point_id=point.id,
            task_id=uuid4(),
            reading_date=READING_DAY,
            value=Decimal(8),
            version=2 if later_edit else 1,
            source="platform" if later_edit else "feishu",
            submitted_at=receipt if later_edit else submitted,
            updated_by=manager.id,
        )
    )
    db_session.add_all(
        [
            EnergyLedgerRevision(
                entity_kind="reading",
                entity_id=reading_id,
                version=version,
                payload={
                    "source": source,
                    "draft": False,
                    "dataset": "电量",
                    "reading_date": str(READING_DAY),
                },
                created_by=manager.id,
                created_at=stamp,
            )
            for version, source, stamp in [
                (1, "feishu", saved),
                (2, "platform", receipt),
            ]
            if version == 1 or later_edit
        ]
    )
    still_sent = add_run("sent", sent)
    completed = add_run("completed", receipt, receipt_attempts=2)
    failed = add_run("submission_failed", receipt)
    wrong_recipient = add_run("completed", receipt, target=str(other.id))
    same_minute = add_run("received", queued + timedelta(seconds=30))
    missing_field = add_run(
        "completed",
        receipt,
        fields={
            **run_data.model_dump(mode="json")["fields"],
            "second": {"point_id": str(uuid4()), "version": 0},
        },
    )
    explicit = add_run(
        "completed",
        receipt,
        sent_at=sent.isoformat(),
        saved_at=(saved + timedelta(seconds=9)).isoformat(),
    )
    await db_session.flush()

    response = await client.get(ENERGY_API + "/notification-runs")
    assert response.status_code == 200
    records = {
        row.id: row
        for row in map(NotificationResponse.model_validate, response.json()["data"])
    }
    assert records[still_sent].sent_at is None
    assert records[still_sent].saved_at is None
    assert records[completed].saved_at == (saved if later_edit else submitted)
    assert records[completed].sent_at is None
    assert records[same_minute].sent_at == queued.replace(second=0)
    assert records[same_minute].saved_at is None
    for run_id in (failed, wrong_recipient, missing_field):
        assert records[run_id].sent_at is None and records[run_id].saved_at is None
    assert records[explicit].sent_at == sent
    assert records[explicit].saved_at == saved + timedelta(seconds=9)


@pytest.mark.asyncio
async def test_notification_filters_combine_before_paging(card_client, db_session):
    client, manager, *_ = card_client
    queued = datetime(2026, 3, 4, tzinfo=UTC)

    def add_run(position, status, recipient, reading_date, *, card=True):
        run_id = uuid4()
        definition = {
            "dataset": "电量",
            "target": str(manager.id),
            "reading_date": reading_date,
            "recipient_name": recipient,
        }
        if card:
            definition.update(kind="entry_card", dispatch="manual")
        db_session.add(
            EnergyNotificationRun(
                id=run_id,
                task_id=run_id,
                delivery_key=f"filter:{run_id}",
                status=status,
                definition=definition,
                created_at=queued + timedelta(minutes=position),
            )
        )
        return str(run_id)

    completed = add_run(1, "completed", "Li%_", "2026-03-03")
    recent_completed = add_run(2, "completed", "Li测试", "2026-03-05")
    unsaved = add_run(3, "sent", "Li测试", "2026-03-04")
    add_run(4, "failed", "Li测试", "2026-03-04")
    receipt = add_run(5, "sent", "Li测试", "2026-03-04", card=False)
    add_run(6, "completed", "其他人", "2026-03-04")
    add_run(7, "completed", "Li测试", "2026-03-06")
    await db_session.flush()

    async def listing(params):
        response = await client.get(ENERGY_API + "/notification-runs", params=params)
        assert response.status_code == 200, response.text
        return response.json()["data"]

    filters = {
        "message_type": "entry_card",
        "recipient": " li ",
        "send_status": "sent",
        "save_status": "completed",
        "reading_date_from": "2026-03-03",
        "reading_date_to": "2026-03-05",
        "page_size": 1,
    }
    assert [row["id"] for row in await listing(filters)] == [recent_completed]
    assert [row["id"] for row in await listing({**filters, "page": 2})] == [completed]
    assert await listing({**filters, "page": 3}) == []
    assert [row["id"] for row in await listing({"recipient": "%_"})] == [completed]
    assert [row["id"] for row in await listing({"save_status": "unsaved"})] == [unsaved]
    receipts = await listing(
        {"message_type": "submission_receipt", "send_status": "sent"}
    )
    assert [(row["id"], row["reading_date"]) for row in receipts] == [
        (receipt, "2026-03-04"),
    ]
    assert receipts[0]["recipient_name"] == "Li测试"
    assert (
        await listing(
            {"message_type": "submission_receipt", "save_status": "completed"}
        )
        == []
    )
    reversed_dates = await client.get(
        ENERGY_API + "/notification-runs",
        params={"reading_date_from": "2026-03-05", "reading_date_to": "2026-03-03"},
    )
    assert reversed_dates.status_code == 422


@pytest.mark.asyncio
async def test_commits_wake_send_save_and_receipt_before_the_next_sweep(
    card_client, db_session, monkeypatch
):
    client, manager, other, unbound, point, bot = card_client
    manager_id, point_id, bot_id = manager.id, point.id, bot.id
    users = [manager_id, other.id, unbound.id]
    day = date(2001, 10, 4)
    assert not await db_session.scalar(
        select(EnergyUsageFact.id).where(EnergyUsageFact.usage_date == day).limit(1)
    )
    factory = async_sessionmaker(db_session.bind, expire_on_commit=False)
    worker = scheduler.EnergyCardWorker()
    loop = asyncio.get_running_loop()
    observed = asyncio.Queue()
    sent = loop.create_future()
    updated = loop.create_future()
    on_wake = worker._on_wake

    def record_wakeup(connection, pid, channel, payload):
        on_wake(connection, pid, channel, payload)
        observed.put_nowait((payload, loop.time()))

    async def send_card(**kwargs):
        sent.set_result((kwargs["content"], loop.time()))
        return FeishuMessageSendResult(ok=True, code=0, message_id="om_wakeup")

    async def update_card(**kwargs):
        updated.set_result((kwargs["content"], loop.time()))
        return FeishuMessageSendResult(ok=True, code=0)

    @asynccontextmanager
    async def admitted(_kind):
        yield

    async def wait_for_run(status):
        async with asyncio.timeout(5), factory() as observer:
            while True:
                run = await observer.scalar(
                    select(EnergyNotificationRun)
                    .where(EnergyNotificationRun.id == queued.id)
                    .execution_options(populate_existing=True)
                )
                assert run is not None
                if run.status == status:
                    return run
                await asyncio.sleep(0.01)

    monkeypatch.setattr(scheduler, "engine", db_session.bind)
    monkeypatch.setattr(scheduler, "async_session_factory", factory)
    monkeypatch.setattr(scheduler, "business_activity", admitted)
    monkeypatch.setattr(entry_cards, "async_session_factory", factory)
    monkeypatch.setattr(worker, "_sync_connection", AsyncMock())
    monkeypatch.setattr(worker, "_on_wake", record_wakeup)
    monkeypatch.setattr(ledger_notifications, "send_feishu_message", send_card)
    monkeypatch.setattr(ledger_notifications, "decrypt_secret", lambda _: "fixture")
    monkeypatch.setattr(
        ledger_notifications.FeishuAuth,
        "get_tenant_access_token",
        AsyncMock(return_value="mock-token"),
    )
    monkeypatch.setattr(entry_cards, "update_feishu_message", update_card)
    await db_session.commit()
    worker_task = asyncio.create_task(worker.run())
    try:
        async with asyncio.timeout(5):
            while observed.empty():
                async with factory() as signal:
                    await wake_entry_card_stage(signal, EntryCardStage.SEND)
                    await signal.commit()
                await asyncio.sleep(0.02)
        while not observed.empty():
            observed.get_nowait()

        async with factory() as discarded:
            await wake_entry_card_stage(discarded, EntryCardStage.SAVE)
            await discarded.rollback()
        response = await client.post(
            ENERGY_API + "/entry-card-sends",
            json={
                "dataset": "电量",
                "reading_date": str(day),
                "recipient_id": str(manager_id),
            },
        )
        assert response.status_code == 200
        queued = EntryCardSendResponse.model_validate(response.json()["data"])
        assert queued.status == "pending"
        await asyncio.sleep(0.05)
        assert not sent.done()
        while not observed.empty():
            assert observed.get_nowait()[0] != EntryCardStage.SAVE
        enqueue_commit = loop.time()
        await db_session.commit()
        content, feishu_accepted = await asyncio.wait_for(sent, timeout=5)
        await wait_for_run("sent")
        form = loads(content)["body"]["elements"][1]["elements"]
        submit = {
            "schema": "2.0",
            "header": {"app_id": BOT.app_id},
            "event": {
                "context": {"open_message_id": "om_wakeup"},
                "operator": {"user_id": FEISHU_USER},
                "action": {
                    "value": form[-1]["behaviors"][0]["value"],
                    "form_value": {item["name"]: "13.5" for item in form[:-1]},
                },
            },
        }
        callback_received = loop.time()
        result = await entry_cards.handle_entry_card_action(submit)
        assert result["toast"]["type"] == "success"
        assert result["toast"]["content"] == f"{day} 电量 · 已收到，正在保存"
        async with asyncio.timeout(5):
            while True:
                stage, saved_commit = await observed.get()
                if stage == EntryCardStage.RECEIPT:
                    break
        receipt, feishu_updated = await asyncio.wait_for(updated, timeout=5)
        assert "已保存到能源台账" in receipt
        async with factory() as observer:
            reading = await observer.scalar(
                select(EnergyReading).where(
                    EnergyReading.point_id == point_id,
                    EnergyReading.reading_date == day,
                )
            )
            assert reading is not None and reading.value == Decimal("13.5")
            assert reading.source == "feishu" and reading.version == 1
        repeat = await entry_cards.handle_entry_card_action(submit)
        assert repeat["toast"]["content"] == f"{day} 电量 · 已保存"
        durations = (
            feishu_accepted - enqueue_commit,
            saved_commit - callback_received,
            feishu_updated - saved_commit,
        )
        assert all(0 <= seconds < 5 for seconds in durations)
        print(
            "Feishu stub round-trip (commit-to-send / callback-to-save / "
            f"save-to-receipt): {' / '.join(f'{t * 1000:.1f} ms' for t in durations)}"
        )
    finally:
        worker.stop()
        try:
            await asyncio.wait_for(worker_task, timeout=5)
        finally:
            await db_session.rollback()
            async with factory.begin() as cleanup:
                for model in (
                    EnergyNotificationRun,
                    EnergyLedgerRevision,
                    EnergyUsageFact,
                ):
                    await cleanup.execute(
                        delete(model).where(model.created_by == manager_id)
                    )
                await cleanup.execute(
                    delete(EnergyReading).where(EnergyReading.point_id == point_id)
                )
                await cleanup.execute(
                    delete(EnergyMeterPoint).where(EnergyMeterPoint.id == point_id)
                )
                await cleanup.execute(
                    delete(EnergyBotConfig).where(EnergyBotConfig.id == bot_id)
                )
                await cleanup.execute(
                    delete(AuditLog).where(AuditLog.user_id.in_(users))
                )
                await cleanup.execute(delete(User).where(User.id.in_(users)))


@pytest.mark.asyncio
async def test_enabled_bot_can_be_saved_without_a_page_link(card_client):
    client, *_ = card_client
    url = ENERGY_API + "/bot-config"
    response = await client.put(
        url, json={"definition": {"app_id": BOT.app_id, "enabled": True}}
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["definition"] == {
        "app_id": BOT.app_id,
        "base_url": "",
        "enabled": True,
    }
    stale = await client.put(
        url, json={"definition": {"app_id": BOT.app_id, "enabled": True}, "version": 0}
    )
    assert stale.status_code == 409
    assert stale.json()["message"] == "机器人配置已被修改，请刷新页面后重新编辑并保存"
    for definition in (
        {"app_id": BOT.app_id, "enabled": True, "base_url": "http://localhost:3000"},
        {"enabled": True},
    ):
        rejected = await client.put(url, json={"definition": definition, "version": 1})
        assert rejected.status_code == 422
    assert (await client.get(url)).json()["data"]["definition"]["base_url"] == ""


@pytest.mark.asyncio
async def test_manual_send_uses_selected_recipient_without_saving_plan(
    card_client, db_session
):
    client, manager, other, unbound, _, _ = card_client
    settings_url = ENERGY_API + "/entry-card-settings"
    send_url = ENERGY_API + "/entry-card-sends"
    body = {"dataset": "电量", "reading_date": str(READING_DAY)}

    response = await client.post(send_url, json={**body, "recipient_id": str(other.id)})
    assert response.status_code == 200, response.text
    queued = EntryCardSendResponse.model_validate(response.json()["data"])
    assert queued.status == "pending" and queued.recipient_name == other.name
    assert queued.queued_count == 1
    run = await db_session.get(EnergyNotificationRun, queued.id)
    assert run is not None
    assert EntryCardRun.model_validate(run.definition).target == other.id
    assert (await client.get(settings_url)).json()["data"]["schedules"] == []

    saved = await client.put(
        settings_url, json=_settings(("电量", manager, "08:00", False))
    )
    assert saved.status_code == 200
    rejected = await client.post(
        send_url, json={**body, "recipient_id": str(unbound.id)}
    )
    assert rejected.status_code == 422
    assert (
        rejected.json()["detail"]["error_code"] == "ENERGY_ENTRY_CARD_RECIPIENT_INVALID"
    )
    forbidden = await client.post(
        send_url,
        json={**body, "recipient_id": str(other.id)},
        headers={"X-Dazah-Page-Key": "energy:reports"},
    )
    assert forbidden.status_code == 403
    response = await client.post(send_url, json={**body, "recipient_id": str(other.id)})
    assert response.status_code == 200
    assert response.json()["data"]["recipient_name"] == other.name
    assert (await client.get(settings_url)).json()["data"] == saved.json()["data"]


@pytest.mark.asyncio
async def test_settings_accept_card_only_users_and_avoid_duplicate_daily_deliveries(
    card_client, db_session
):
    client, manager, other, unbound, _, _ = card_client
    settings_url = ENERGY_API + "/entry-card-settings"
    response = await client.get(settings_url)
    assert response.status_code == 200
    options = EntryCardSettings.model_validate(response.json()["data"])
    assert options.version == 0
    assert {manager.id, other.id} <= {person.id for person in options.people}
    assert unbound.id not in {person.id for person in options.people}
    assert "feishu_user_id" not in response.text
    denied = await client.put(
        settings_url,
        json=_settings(("电量", manager, "08:00", False)),
        headers={"X-Dazah-Page-Key": "energy:reports"},
    )
    assert denied.status_code == 403
    bad = await client.put(
        settings_url, json=_settings(("电量", unbound, "08:00", False))
    )
    assert bad.status_code == 422
    assert bad.json()["detail"]["error_code"] == "ENERGY_ENTRY_CARD_RECIPIENT_INVALID"
    payload = _settings(
        ("电量", manager, "08:00", True),
        ("蒸汽码", other, "11:00", False),
    )
    payload["schedules"].extend(
        [
            {"dataset": "饮用水码", "send_time": "08:30"},
            {"dataset": "冰水码", "recipient_id": str(manager.id)},
            {"dataset": "循环水码"},
        ]
    )
    response = await client.put(settings_url, json=payload)
    assert response.status_code == 200, response.text
    saved = EntryCardSettings.model_validate(response.json()["data"])
    assert saved.version == 1
    assert [(row.dataset, row.recipient_id) for row in saved.schedules] == [
        ("电量", manager.id),
        ("蒸汽码", other.id),
        ("饮用水码", None),
        ("冰水码", manager.id),
    ]
    assert saved.schedules[2].send_time == "08:30"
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

    completed = saved.model_dump(mode="json", include={"version", "schedules"})
    completed["schedules"][2]["recipient_id"] = str(manager.id)
    response = await client.put(settings_url, json=completed)
    assert response.status_code == 200, response.text
    await queue_daily_entry_cards(db_session, tomorrow_0900)
    ready = await db_session.scalar(
        select(EnergyNotificationRun).where(
            EnergyNotificationRun.definition["target"].astext == str(manager.id),
            EnergyNotificationRun.definition["dataset"].astext == "饮用水码",
        )
    )
    assert ready is not None
    ready_run = EntryCardRun.model_validate(ready.definition)
    assert ready_run.reading_date == tomorrow_0900.date()
    assert ready_run.dispatch == "daily"


@pytest.mark.asyncio
@pytest.mark.parametrize("rebound", [False, True])
async def test_field_assignments_dispatch_only_owned_fields_and_save_independently(
    card_client, db_session, monkeypatch, rebound
):
    client, manager, other, unbound, first, _ = card_client
    grants = await PagePermissionService().effective_grants(db_session, user=other)
    assert not any(
        grant.page_key == "energy:reports" and "operate" in grant.permissions
        for grant in grants
    )
    definition = MeterDefinition.model_validate(first.definition).model_copy(
        update={
            "code": f"entry_card_{uuid4().hex}",
            "name": "第二车间电表",
            "source_column": 4,
        }
    )
    second = EnergyMeterPoint(
        code=definition.code, definition=definition.model_dump(mode="json")
    )
    db_session.add(second)
    await db_session.flush()
    settings_url = ENERGY_API + "/entry-card-settings"
    send_url = ENERGY_API + "/entry-card-sends"
    options = EntryCardSettings.model_validate(
        (await client.get(settings_url)).json()["data"]
    )
    assert {first.id, second.id} <= {
        field.point_id for field in options.field_options["电量"]
    }
    assignments = [
        {"recipient_id": str(owner.id), "point_ids": [str(point.id)]}
        for owner, point in ((manager, first), (other, second))
    ]
    body = {"dataset": "电量", "reading_date": str(READING_DAY)}
    plan = {"dataset": "电量", "send_time": "08:00", "assignments": assignments}
    outside = await client.put(
        settings_url, json={"version": 0, "schedules": [{**plan, "dataset": "空气码"}]}
    )
    assert outside.status_code == 422
    assert outside.json()["detail"]["error_code"] == "ENERGY_ENTRY_CARD_FIELDS_INVALID"
    duplicate = await client.post(
        send_url,
        json={
            **body,
            "assignments": [
                assignments[0],
                {**assignments[1], "point_ids": [str(first.id)]},
            ],
        },
    )
    assert duplicate.status_code == 422
    denied = await client.post(
        send_url,
        json={
            **body,
            "assignments": [
                assignments[0],
                {**assignments[1], "recipient_id": str(unbound.id)},
            ],
        },
    )
    assert denied.status_code == 422
    assert (
        denied.json()["detail"]["error_code"] == "ENERGY_ENTRY_CARD_RECIPIENT_INVALID"
    )
    dispatches = select(EnergyNotificationRun).where(
        EnergyNotificationRun.definition["target"].astext.in_(
            [str(manager.id), str(other.id)]
        )
    )
    assert not (await db_session.scalars(dispatches)).all()

    saved = await client.put(settings_url, json={"version": 0, "schedules": [plan]})
    assert saved.status_code == 200, saved.text
    assert saved.json()["data"]["schedules"][0]["assignments"] == assignments
    response = await client.post(send_url, json=body)
    assert response.status_code == 200, response.text
    assert (
        EntryCardSendResponse.model_validate(response.json()["data"]).queued_count == 2
    )

    @asynccontextmanager
    async def callback_session():
        yield db_session

    monkeypatch.setattr(entry_cards, "async_session_factory", callback_session)
    monkeypatch.setattr(db_session, "commit", AsyncMock(side_effect=db_session.flush))
    runs = (await db_session.scalars(dispatches)).all()
    assert len(runs) == 2
    expected = {manager.id: (first.id, "6"), other.id: (second.id, "7")}
    for run in runs:
        queued = EntryCardRun.model_validate(run.definition)
        point_id, value = expected[queued.target]
        assert queued.point_ids == [point_id]
        prepared = await entry_cards.prepare_entry_card(db_session, run, BOT)
        assert prepared is not None
        user_id, card_json = prepared
        assert user_id == (
            manager.feishu_user_id
            if queued.target == manager.id
            else other.feishu_user_id
        )
        [field_name] = EntryCardRun.model_validate(run.definition).fields
        form = loads(card_json)["body"]["elements"][1]["elements"]
        assert [field["name"] for field in form[:-1]] == [field_name]
        run.message_id = f"om_{run.id.hex}"
        run.status = "sent"
        await db_session.flush()
        event = {
            "schema": "2.0",
            "header": {"app_id": BOT.app_id},
            "event": {
                "context": {"open_message_id": run.message_id},
                "operator": {"user_id": user_id},
                "action": {
                    "value": form[-1]["behaviors"][0]["value"],
                    "form_value": {field_name: value, "other_recipient_field": "10"},
                },
            },
        }
        rejected = await entry_cards.handle_entry_card_action(event)
        assert rejected and rejected["toast"]["type"] == "error"
        event["event"]["action"]["form_value"] = {field_name: value}
        accepted = await entry_cards.handle_entry_card_action(event)
        assert accepted and accepted["toast"]["type"] == "success"

    if rebound:
        other.feishu_user_id = uuid4().hex
        await db_session.flush()
    await entry_cards.apply_entry_card_submissions(db_session, BOT)
    readings = (
        await db_session.scalars(
            select(EnergyReading).where(
                EnergyReading.point_id.in_([first.id, second.id])
            )
        )
    ).all()
    assert {(item.updated_by, item.point_id, item.value) for item in readings} == {
        (owner, point_id, Decimal(value))
        for owner, (point_id, value) in expected.items()
        if not rebound or owner != other.id
    }
    for run in runs:
        if rebound and EntryCardRun.model_validate(run.definition).target == other.id:
            assert run.status == "submission_failed"
            assert run.error == "收件人的账号状态或飞书绑定已变更"
        else:
            assert run.status == "completed"

    tomorrow = datetime.now(UTC).replace(hour=1, minute=0) + timedelta(days=1)
    await queue_daily_entry_cards(db_session, tomorrow)
    await queue_daily_entry_cards(db_session, tomorrow)
    daily = [
        item
        for row in (await db_session.scalars(dispatches)).all()
        if (item := EntryCardRun.model_validate(row.definition)).dispatch == "daily"
    ]
    assert len(daily) == 2
    assert {item.target: item.point_ids for item in daily} == {
        owner: [point_id] for owner, (point_id, _) in expected.items()
    }


@pytest.mark.asyncio
async def test_entry_card_catalog_and_assigned_cards_follow_workbook_changes(
    card_client, db_session
):
    client, manager, other, _, point, _ = card_client
    point.definition = {**point.definition, "name": "开发验证 · 车间电表〔C列〕"}
    await db_session.flush()
    day = datetime.now(SHANGHAI).date()
    period = {"year": day.year, "month": day.month, "dataset": "电量"}
    report_url = f"{ENERGY_API}/reporting/workbook"
    settings_url = f"{ENERGY_API}/entry-card-settings"
    send_url = f"{ENERGY_API}/entry-card-sends"
    report_headers = {"X-Dazah-Page-Key": "energy:reports"}

    async def options():
        response = await client.get(settings_url)
        assert response.status_code == 200, response.text
        return {
            item["column"]: item
            for item in response.json()["data"]["field_options"]["电量"]
        }

    assert (await options())[3]["name"] == "车间电表"
    schedule = {
        "dataset": "电量",
        "assignments": [
            {"recipient_id": str(manager.id), "point_ids": [str(point.id)]},
        ],
    }
    saved = await client.put(settings_url, json={"version": 0, "schedules": [schedule]})
    assert saved.status_code == 200, saved.text
    edited = await client.put(
        report_url,
        headers=report_headers,
        json={
            **period,
            "version": 0,
            "fields": [
                {"column": 3, "label": "开发验证 · 东区用电量〔C列〕（原表数值单位）"},
            ],
        },
    )
    assert edited.status_code == 200, edited.text
    updated = (await options())[3]
    assert updated["name"] == "东区用电量" and updated["point_id"] == str(point.id)

    body = {"dataset": "电量", "reading_date": str(day)}
    response = await client.post(send_url, json=body)
    assert response.status_code == 200, response.text
    queued = EntryCardSendResponse.model_validate(response.json()["data"])
    run = await db_session.get(EnergyNotificationRun, queued.id)
    assert run is not None
    prepared = await entry_cards.prepare_entry_card(db_session, run, BOT)
    assert prepared is not None
    assert "东区用电量" in prepared[1] and "开发验证" not in prepared[1]

    edited = await client.put(
        report_url,
        headers=report_headers,
        json={
            **period,
            "version": edited.json()["data"]["edit_version"],
            "fields": [
                {"column": 3, "label": "东区用电量", "feishu_input": True},
                {
                    "column": 46,
                    "label": "新采集站",
                    "create": True,
                    "feishu_input": True,
                },
            ],
        },
    )
    assert edited.status_code == 200, edited.text
    catalog = await options()
    assert catalog[3]["point_id"] == str(point.id)
    assert catalog[46]["name"] == "新采集站"
    response = await client.post(
        send_url,
        json={
            **body,
            "assignments": [
                {"recipient_id": str(other.id), "point_ids": [catalog[46]["point_id"]]},
            ],
        },
    )
    assert response.status_code == 200, response.text
    queued = EntryCardSendResponse.model_validate(response.json()["data"])
    run = await db_session.get(EnergyNotificationRun, queued.id)
    assert run is not None
    prepared = await entry_cards.prepare_entry_card(db_session, run, BOT)
    assert prepared is not None
    assert "新采集站" in prepared[1] and "东区用电量" not in prepared[1]
    card = EntryCardRun.model_validate(run.definition)
    assert card.workbook_mode
    card.values = entry_cards._submission(card, {next(iter(card.fields)): "7"})
    run.status, run.definition = "received", card.model_dump(mode="json")
    await db_session.flush()
    await entry_cards.apply_entry_card_submissions(db_session, BOT)
    report = await client.get(report_url, headers=report_headers, params=period)
    assert report.json()["data"]["rows"][day.day - 1]["cells"]["46"]["value"] == "7"
    assert run.status == "completed"


@pytest.mark.asyncio
async def test_callback_recovers_only_one_original_message(db_session, monkeypatch):
    run_id = uuid4()
    data = EntryCardRun(
        dataset="电量",
        reading_date=READING_DAY,
        target=uuid4(),
        dispatch="manual",
        app_id=BOT.app_id,
        feishu_user_id=FEISHU_USER,
    )
    item = DirectReadingItem(point_id=uuid4(), name="电表", unit="kWh", precision=2)
    _, card = entry_cards.build_entry_cards(run_id, data, BOT, [item])[0]
    message = f"om_{run_id.hex}"

    def add_card(key):
        row = EnergyNotificationRun(
            id=key,
            task_id=key,
            delivery_key=f"callback:{key}",
            status="sent",
            message_id=message,
            attempts=1,
            definition=card.model_dump(mode="json"),
        )
        db_session.add(row)
        return row

    run = add_card(run_id)
    await db_session.flush()

    @asynccontextmanager
    async def session():
        yield db_session

    monkeypatch.setattr(entry_cards, "async_session_factory", session)
    monkeypatch.setattr(db_session, "commit", AsyncMock(side_effect=db_session.flush))

    async def submit(key=None, mid=message, operator=FEISHU_USER, app=BOT.app_id):
        value = {"module": "entry_card", "card_revision": 2}
        if key is not None:
            value["run_id"] = key
        result = await entry_cards.handle_entry_card_action(
            {
                "schema": "2.0",
                "header": {"app_id": app},
                "event": {
                    "context": {"open_message_id": mid},
                    "operator": {"user_id": operator},
                    "action": {"value": value, "form_value": {"reading_1": "0"}},
                },
            }
        )
        return result["toast"]

    assert (await submit(mid=""))["type"] == "error"
    assert (await submit(operator="other"))["type"] == "error"
    assert (await submit(app="other"))["type"] == "error"
    assert (await submit(str(uuid4()), mid="om_unknown"))["type"] == "error"
    duplicate = add_card(uuid4())
    await db_session.flush()
    assert (await submit())["type"] == "error"
    duplicate.is_deleted = True
    await db_session.flush()
    assert (await submit(str(duplicate.id)))["type"] == "error"
    db_session.commit.assert_not_awaited()
    assert (await submit())["type"] == "success"
    assert run.status == "received"
    assert EntryCardRun.model_validate(run.definition).values[0].value == 0
    assert (await submit("malformed"))["type"] == "info"
    assert (await submit(str(uuid4())))["type"] == "info"
    db_session.commit.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stale", "reading_value", "manual_retry"),
    [(False, "13.5", False), (False, "0", True), (True, "13.5", False)],
)
async def test_card_submission_rechecks_identity_and_uses_original_sheet_write(
    card_client, db_session, monkeypatch, stale, reading_value, manual_retry
):
    client, manager, _, outsider, point, bot = card_client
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
    queued = EntryCardSendResponse.model_validate(response.json()["data"])
    assert queued.is_entry_card and queued.status == "pending"
    assert queued.recipient_name == manager.name
    run = await db_session.get(EnergyNotificationRun, queued.id)
    assert run is not None

    monkeypatch.setattr(db_session, "commit", db_session.flush)
    sender = AsyncMock(
        return_value=FeishuMessageSendResult(ok=True, code=0, message_id="om_test")
    )
    update_card = AsyncMock(
        side_effect=[FeishuMessageSendResult(ok=False, code=230001)]
        * (3 if manual_retry else 1)
        + [FeishuMessageSendResult(ok=True, code=0)]
    )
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
    assert content["header"]["title"]["content"] == "待填报 · 电量"
    assert content["header"]["subtitle"]["content"] == f"数据日期：{READING_DAY}"
    assert "待填字段 · 1 项" in content["body"]["elements"][0]["content"]
    form = content["body"]["elements"][1]["elements"]
    field_name = "reading_1"
    assert form[0]["name"] == field_name
    assert form[0]["placeholder"]["content"] == "kWh · 最多 3 位小数"
    assert form[0]["width"] == "fill"
    assert form[-1]["name"] == "submit_energy_readings"
    assert form[-1]["form_action_type"] == "submit"
    assert "action_type" not in form[-1]
    callback_value = form[-1]["behaviors"][0]["value"]
    assert callback_value["card_revision"] == 2

    @asynccontextmanager
    async def callback_session():
        yield db_session

    monkeypatch.setattr(entry_cards, "async_session_factory", callback_session)
    monkeypatch.setattr(db_session, "commit", AsyncMock(side_effect=db_session.flush))
    values = {field_name: reading_value}
    event = {
        "schema": "2.0",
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
    event["event"]["action"]["value"] = {
        "module": "entry_card",
        "run_id": str(run.id),
    }
    legacy_response = await entry_cards.handle_entry_card_action(event)
    assert legacy_response["toast"]["type"] == "error"
    assert "已停用" in legacy_response["toast"]["content"]
    assert run.status == "sent"
    event["event"]["action"]["value"] = callback_value
    values[str(uuid4())] = "5"
    result = await entry_cards.handle_entry_card_action(event)
    assert result["toast"]["type"] == "error"
    for invalid_form, reason in (
        ({}, "不能为空"),
        ({field_name: "  "}, "不能为空"),
        ({field_name: "未抄表"}, "必须填写非负数字"),
        ({field_name: "12kWh"}, "必须填写非负数字"),
        ({field_name: "1_000"}, "必须填写非负数字"),
        ({field_name: "1e3"}, "必须填写非负数字"),
        ({field_name: "-1"}, "必须填写非负数字"),
        ({field_name: "NaN"}, "必须填写非负数字"),
        ({field_name: "1.2345"}, "最多保留 3 位小数"),
        ({field_name: "0.000000001"}, "超出允许的数值范围或小数位数"),
    ):
        event["event"]["action"]["form_value"] = invalid_form
        rejected = await entry_cards.handle_entry_card_action(event)
        assert rejected["toast"]["type"] == "error"
        assert "车间电表" in rejected["toast"]["content"]
        assert reason in rejected["toast"]["content"]
        assert run.status == "sent"
        assert EntryCardRun.model_validate(run.definition).values == []
    db_session.commit.assert_not_awaited()

    event["event"]["action"]["form_value"] = {field_name: reading_value}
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
    assert reading.value == Decimal(7 if stale else reading_value)
    assert reading.source == ("test_platform" if stale else "feishu")
    assert reading.updated_by == manager.id
    history = await db_session.scalar(
        select(EnergyLedgerRevision).where(EnergyLedgerRevision.entity_id == reading.id)
    )
    assert history is not None and history.created_by == manager.id
    assert run.status == ("submission_failed" if stale else "completed")
    assert bool(EntryCardRun.model_validate(run.definition).values) == stale
    now = datetime.now(UTC)
    await ledger_notifications.deliver_notification_receipts(db_session, now)
    assert run.next_attempt_at == now + timedelta(seconds=30)
    await ledger_notifications.deliver_notification_receipts(
        db_session, now + timedelta(seconds=1)
    )
    update_card.assert_awaited_once()
    await ledger_notifications.deliver_notification_receipts(
        db_session, now + timedelta(seconds=30)
    )
    if manual_retry:
        retry_url = f"{ENERGY_API}/entry-card-receipts/{run.id}/retry"
        assert (await client.post(retry_url)).status_code == 409
        await ledger_notifications.deliver_notification_receipts(
            db_session, now + timedelta(seconds=60)
        )
        assert run.next_attempt_at is None and update_card.await_count == 3
        assert EntryCardRun.model_validate(run.definition).receipt_failed

        for user in (manager, outsider):
            user.role = "user"
            db_session.add(
                UserPageGrant(
                    user_id=user.id,
                    page_key="energy:reports",
                    permissions=["access", "query", "operate"],
                    scope_type="not_applicable",
                )
            )
        await db_session.flush()
        actor = outsider

        async def current_user():
            return actor

        monkeypatch.setitem(app.dependency_overrides, get_current_user, current_user)
        entry_page = {"X-Dazah-Page-Key": "energy:reports"}
        receipt_list = ENERGY_API + "/entry-card-receipts"
        receipt_query = {"dataset": "电量", "reading_date": str(READING_DAY)}
        denied = await client.get(
            receipt_list, params=receipt_query, headers=entry_page
        )
        assert denied.status_code == 200 and denied.json()["data"] == []
        assert (await client.post(retry_url, headers=entry_page)).status_code == 404

        actor = manager
        assert not await EnergyLedgerService(db_session, actor).is_manager()
        eligible = await client.get(
            receipt_list, params=receipt_query, headers=entry_page
        )
        assert eligible.status_code == 200
        own_cards = eligible.json()["data"]
        assert [(row["id"], row["receipt_status"]) for row in own_cards] == [
            (str(run.id), "failed"),
        ]
        requeued = await client.post(retry_url, headers=entry_page)
        assert requeued.status_code == 200, requeued.text
        assert requeued.json()["data"]["receipt_status"] == "pending"
        assert requeued.json()["data"]["status"] == "completed"
        assert (await client.post(retry_url, headers=entry_page)).status_code == 409
        await ledger_notifications.deliver_notification_receipts(
            db_session, now + timedelta(seconds=61)
        )
        await ledger_notifications.deliver_notification_receipts(
            db_session, now + timedelta(seconds=90)
        )
        assert not EntryCardRun.model_validate(run.definition).receipt_failed
        finished = await client.get(
            receipt_list, params=receipt_query, headers=entry_page
        )
        assert finished.status_code == 200 and finished.json()["data"] == []
        saved_readings = await db_session.scalars(
            select(EnergyReading).where(EnergyReading.point_id == point.id)
        )
        assert [saved.id for saved in saved_readings] == [reading.id]
        assert reading.value == Decimal(0) and reading.version == 1
        revisions = await db_session.scalars(
            select(EnergyLedgerRevision).where(
                EnergyLedgerRevision.entity_id == reading.id
            )
        )
        assert [revision.id for revision in revisions] == [history.id]
    assert run.next_attempt_at is None
    assert update_card.await_count == (4 if manual_retry else 2)
    assert update_card.call_args.kwargs["message_id"] == "om_test"
    receipt = update_card.call_args.kwargs["content"]
    assert ("数据已被修改" if stale else "已保存到能源台账") in receipt
    detail = f"车间电表：{reading_value} kWh"
    for attempt in update_card.await_args_list:
        assert (detail in attempt.kwargs["content"]) is not stale
    assert "receipt_lines" not in run.definition
    receipt_json = loads(receipt)
    assert receipt_json["schema"] == "2.0"
    assert receipt_json["header"]["template"] == ("red" if stale else "green")
    assert receipt_json["header"]["title"]["content"] == (
        "未保存 · 电量" if stale else "已保存 · 电量"
    )
    assert entry_cards.SUBMIT_BUTTON_NAME not in receipt
    assert [component["tag"] for component in receipt_json["body"]["elements"]] == [
        "div",
        "button",
    ]


@pytest.mark.asyncio
async def test_retry_rebuilds_an_old_part_without_using_its_payload(
    card_client, db_session, monkeypatch
):
    client, manager, _, _, point, _ = card_client
    run_id = uuid4()
    data = EntryCardRun(
        dataset="电量",
        reading_date=READING_DAY,
        target=manager.id,
        dispatch="manual",
        app_id=BOT.app_id,
        recipient_name=manager.name,
        feishu_user_id=FEISHU_USER,
        part_number=2,
        part_count=3,
    )
    previous = data.model_dump(mode="json", exclude={"card_payload"})
    previous["card_content"] = "obsolete stored payload"
    previous["fields"] = {"meter_8": {"point_id": str(point.id), "version": 0}}
    other = MeterDefinition.model_validate(point.definition).model_copy(
        update={"code": f"entry_card_{uuid4().hex}", "source_column": 4}
    )
    db_session.add(
        EnergyMeterPoint(code=other.code, definition=other.model_dump(mode="json"))
    )
    run = EnergyNotificationRun(
        id=run_id,
        task_id=run_id,
        delivery_key=f"test:{run_id}",
        definition=previous,
        status="failed",
        attempts=1,
    )
    db_session.add(run)
    await db_session.flush()
    monkeypatch.setattr(ledger_notifications, "decrypt_secret", lambda _: "fixture")
    monkeypatch.setattr(
        ledger_notifications.FeishuAuth,
        "get_tenant_access_token",
        AsyncMock(return_value="mock-token"),
    )
    request = Request("POST", "https://open.feishu.cn/open-apis/im/v1/messages")
    rejection = HTTPStatusError(
        "bad request",
        request=request,
        response=Response(400, json={"code": 230099, "msg": "private provider detail"}),
    )
    sender = AsyncMock(
        side_effect=[
            rejection,
            FeishuMessageSendResult(ok=True, code=0, message_id="om_retried"),
        ]
    )
    monkeypatch.setattr(ledger_notifications, "send_feishu_message", sender)
    monkeypatch.setattr(db_session, "commit", db_session.flush)
    retry_url = ENERGY_API + f"/notification-runs/{run_id}/retry"

    assert (await client.post(retry_url)).status_code == 200
    await ledger_notifications.deliver_notifications(db_session, datetime.now(UTC))
    assert run.status == "failed"
    assert run.error == "飞书拒绝卡片内容，请核对卡片格式（错误码：230099）"
    first = sender.await_args.kwargs
    card = loads(first["content"])
    assert card["header"]["title"]["content"] == "待填报 · 电量（第 2/3 张）"
    new_input, submit = card["body"]["elements"][1]["elements"]
    assert new_input["name"] == "reading_1"
    assert submit["name"] == "submit_energy_readings"
    assert "action_type" not in submit
    assert submit["behaviors"][0]["value"] == {
        "module": "entry_card",
        "card_revision": 2,
        "run_id": str(run_id),
        "ref": run.definition["callback_ref"],
    }
    assert "card_content" not in run.definition
    rebuilt = EntryCardRun.model_validate(run.definition)
    assert rebuilt.fields["reading_1"].point_id == point.id
    assert rebuilt.card_payload == first["content"]

    assert (await client.post(retry_url)).status_code == 200
    await ledger_notifications.deliver_notifications(db_session, datetime.now(UTC))
    assert run.status == "sent" and run.message_id == "om_retried"
    assert sender.await_args.kwargs == first


def test_schedule_uses_shanghai_date_and_waits_until_next_day_after_late_save():
    now = datetime(2026, 4, 1, 16, 5, tzinfo=UTC)
    plan = EntryCardPlan(
        dataset="空气码",
        recipient_id=uuid4(),
        send_time="00:01",
        previous_day=True,
        active_since=now,
    )
    assert not due_entry_cards(plan, now)
    [run] = due_entry_cards(plan, now + timedelta(days=1))
    assert run.reading_date == date(2026, 4, 2)


def test_card_labels_show_only_the_original_field_names():
    run_id = uuid4()
    data = EntryCardRun(
        dataset="饮用水码", reading_date=READING_DAY, target=uuid4(), dispatch="manual"
    )
    items = [
        DirectReadingItem(
            point_id=uuid4(),
            name="开发验证·102-2大超（霉酚酸使用）",
            unit="原表数值单位",
            precision=2,
        ),
        DirectReadingItem(
            point_id=uuid4(),
            name="开发验证 · 202 提炼车间",
            unit="m³",
            precision=2,
        ),
        DirectReadingItem(
            point_id=uuid4(),
            name="东区·开发验证管道",
            unit="m³",
            precision=2,
        ),
    ]
    _, card = entry_cards.build_entry_cards(run_id, data, BOT, items)[0]
    assert card.card_payload is not None
    form = loads(card.card_payload)["body"]["elements"][1]["elements"]
    assert [field["label"]["content"] for field in form[:-1]] == [
        "102-2大超（霉酚酸使用）",
        "202 提炼车间",
        "东区·开发验证管道",
    ]
    assert {field.point_id for field in card.fields.values()} == {
        item.point_id for item in items
    }


def test_long_form_folds_with_its_submit_and_preserves_error_labels():
    data = EntryCardRun(
        dataset="蒸汽码", reading_date=READING_DAY, target=uuid4(), dispatch="daily"
    )
    items = [
        DirectReadingItem(point_id=uuid4(), name=f"蒸汽表{i}", precision=0, unit="吨")
        for i in range(4)
    ]
    _, card = entry_cards.build_entry_cards(uuid4(), data, BOT, items)[0]
    assert card.card_payload
    content = loads(card.card_payload)
    assert str(READING_DAY) in content["config"]["summary"]["content"]
    assert content["body"]["elements"][0]["content"] == "**待填字段 · 4 项**"
    (panel,) = content["body"]["elements"][1]["elements"]
    assert panel["tag"] == "collapsible_panel" and not panel["expanded"]
    assert "蒸汽表0" in panel["header"]["title"]["content"]
    assert len(panel["elements"]) == 5
    assert panel["elements"][-1]["form_action_type"] == "submit"
    form = dict.fromkeys(card.fields, "0.0")
    form["reading_4"] = "1.2"
    with pytest.raises(entry_cards.AppException, match="蒸汽表3.*整数"):
        entry_cards._submission(card, form)
    form["reading_4"] = "2"
    card.values = entry_cards._submission(card, form)
    assert [v.value for v in card.values] == [0, 0, 0, 2]
    card.values.reverse()
    card.receipt_lines = entry_cards.submission_lines(card)
    card.card_payload = None
    card.values = []
    receipt = loads(entry_cards._card(card, BOT, "已保存", state="已保存"))
    details = receipt["body"]["elements"][1]
    assert details["tag"] == "collapsible_panel" and not details["expanded"]
    assert details["elements"][0]["text"]["content"].splitlines() == [
        "蒸汽表0：0.0 吨",
        "蒸汽表1：0.0 吨",
        "蒸汽表2：0.0 吨",
        "蒸汽表3：2 吨",
    ]


def test_cards_exclude_existing_values_and_split_at_the_component_limit(monkeypatch):
    monkeypatch.setattr(entry_cards, "MAX_ESCAPED_CARD_BYTES", 100_000)
    item = DirectReadingItem(
        point_id=uuid4(), name="表码", precision=2, unit="吨", value=Decimal(4)
    )
    run_id = uuid4()
    data = EntryCardRun(
        dataset="蒸汽码", reading_date=READING_DAY, target=uuid4(), dispatch="daily"
    )
    cards = entry_cards.build_entry_cards(
        run_id,
        data,
        BOT,
        [item, item.model_copy(update={"point_id": uuid4(), "value": None})],
    )
    card = cards[0][1]
    assert card.card_payload is not None
    assert '"name":"reading_1"' not in card.card_payload
    assert item.point_id not in {field.point_id for field in card.fields.values()}
    assert card.part_number is None
    assert "part_number" not in card.model_dump()
    large = [
        item.model_copy(update={"point_id": uuid4(), "value": None, "version": index})
        for index in range(65)
    ]
    parts = entry_cards.build_entry_cards(run_id, data, BOT, large)
    assert [(part.part_number, part.part_count) for _, part in parts] == [
        (1, 2),
        (2, 2),
    ]
    assert [len(part.fields) for _, part in parts] == [63, 2]
    assert parts == entry_cards.build_entry_cards(run_id, data, BOT, large)
    assert {
        point.point_id: point.version
        for _, part in parts
        for point in part.fields.values()
    } == {value.point_id: value.version for value in large}
    for part_id, part in parts:
        assert part.card_payload is not None
        content = loads(part.card_payload)
        assert f"{part.part_number}/2" in content["header"]["title"]["content"]
        elements = content["body"]["elements"]
        assert elements[-1]["behaviors"][0]["default_url"].endswith(
            "reading_date=2026-03-03"
        )
        controls = elements[1]["elements"]
        if part.part_number == 1:
            controls = controls[0]["elements"]
        assert controls[-1]["behaviors"][0]["value"]["run_id"] == str(part_id)


def test_card_size_limit_and_optional_links():
    bot = BotDefinition(enabled=True, app_id=BOT.app_id)
    run_id = uuid4()
    data = EntryCardRun(
        dataset="蒸汽码", reading_date=READING_DAY, target=uuid4(), dispatch="daily"
    )
    items = [
        DirectReadingItem(point_id=uuid4(), name='表码"\\' * 40, precision=2, unit="吨")
        for _ in range(100)
    ]
    parts = entry_cards.build_entry_cards(run_id, data, bot, items)
    assert len(parts) > 1
    assert sum(len(part.fields) for _, part in parts) == len(items)
    for _, part in parts:
        assert part.card_payload is not None
        assert "open_url" not in part.card_payload
        request = dumps(
            {
                "receive_id": FEISHU_USER,
                "msg_type": "interactive",
                "content": part.card_payload,
                "uuid": str(uuid4()),
            },
            ensure_ascii=False,
        )
        assert len(request.encode()) < 30_000

    complete = [item.model_copy(update={"value": Decimal(1)}) for item in items]
    no_form = entry_cards.build_entry_cards(run_id, data, bot, complete)[0][1]
    assert no_form.fields == {}
    assert no_form.card_payload is not None
    assert "该表已无待填报字段" in no_form.card_payload
    assert "open_url" not in no_form.card_payload
    notice_run = EnergyNotificationRun(
        definition={"dataset": "蒸汽码", "reading_date": str(READING_DAY), "count": 1},
    )
    receipt = loads(ledger_notifications._submission_notice(notice_run, bot))
    assert receipt["schema"] == "2.0"
    assert [component["tag"] for component in receipt["body"]["elements"]] == ["div"]
    linked = loads(ledger_notifications._submission_notice(notice_run, BOT))
    button = linked["body"]["elements"][-1]
    assert button["tag"] == "button"
    assert button["behaviors"][0]["type"] == "open_url"
    assert button["behaviors"][0]["default_url"].startswith(
        "https://energy.test/energy/reports?"
    )


@pytest.mark.asyncio
async def test_prepared_card_uses_the_live_report_link_without_changing_fields(
    monkeypatch,
) -> None:
    actor = SimpleNamespace(id=uuid4(), feishu_user_id=FEISHU_USER)
    monkeypatch.setattr(entry_cards, "entry_actor", AsyncMock(return_value=actor))
    form = {"tag": "form", "elements": [{"tag": "input", "name": "electricity"}]}
    cached = entry_cards.render_energy_card(
        "电量填报",
        "待填写",
        form=form,
        link=("旧入口", "https://energy.test/energy/entry"),
    )
    data = EntryCardRun(
        dataset="电量",
        reading_date=READING_DAY,
        target=actor.id,
        dispatch="daily",
        card_payload=cached,
    )
    run = EnergyNotificationRun(definition=data.model_dump(mode="json"))
    prepared = await entry_cards.prepare_entry_card(AsyncMock(), run, BOT)
    assert prepared is not None and prepared[0] == FEISHU_USER
    elements = loads(prepared[1])["body"]["elements"]
    assert elements[1] == form
    url = elements[-1]["behaviors"][0]["default_url"]
    assert url.startswith("https://energy.test/energy/reports?")
    assert f"reading_date={READING_DAY}" in url
    assert EntryCardRun.model_validate(run.definition).card_payload == prepared[1]


@pytest.mark.asyncio
async def test_split_cards_retry_and_submit_independently(
    card_client, db_session, monkeypatch
):
    client, manager, _, _, point, bot = card_client
    definition = BotDefinition(enabled=True, app_id=BOT.app_id)
    bot.definition = definition.model_dump(mode="json")
    for column in (4, 5):
        meter = MeterDefinition.model_validate(point.definition).model_copy(
            update={"code": f"entry_card_{uuid4().hex}", "source_column": column}
        )
        db_session.add(
            EnergyMeterPoint(code=meter.code, definition=meter.model_dump(mode="json"))
        )
    await db_session.flush()
    response = await client.put(
        ENERGY_API + "/entry-card-settings",
        json=_settings(("电量", manager, None, False)),
    )
    assert response.status_code == 200
    response = await client.post(
        ENERGY_API + "/entry-card-sends",
        json={"dataset": "电量", "reading_date": str(READING_DAY)},
    )
    assert response.status_code == 200
    first_id = EntryCardSendResponse.model_validate(response.json()["data"]).id

    monkeypatch.setattr(entry_cards, "MAX_CARD_COMPONENTS", 12)
    monkeypatch.setattr(ledger_notifications, "decrypt_secret", lambda _: "fixture")
    monkeypatch.setattr(
        ledger_notifications.FeishuAuth,
        "get_tenant_access_token",
        AsyncMock(return_value="mock-token"),
    )
    sender = AsyncMock(
        side_effect=[
            FeishuMessageSendResult(ok=True, code=0, message_id="om_part1"),
            FeishuMessageSendResult(ok=False, code=230001),
            FeishuMessageSendResult(ok=True, code=0, message_id="om_part2"),
        ]
    )
    monkeypatch.setattr(ledger_notifications, "send_feishu_message", sender)
    update = AsyncMock(return_value=FeishuMessageSendResult(ok=True, code=0))
    monkeypatch.setattr(entry_cards, "update_feishu_message", update)

    monkeypatch.setattr(db_session, "commit", db_session.flush)
    await ledger_notifications.deliver_notifications(db_session, datetime.now(UTC))
    sender.assert_not_called()
    await db_session.flush()
    response = await client.get(ENERGY_API + "/notification-runs")
    assert response.status_code == 200
    first, second = [
        NotificationResponse.model_validate(row)
        for row in response.json()["data"]
        if row["part_count"] == 2
    ]
    assert first.id == first_id and second.id != first_id
    assert [(row.part_number, row.status) for row in (first, second)] == [
        (1, "pending"),
        (2, "pending"),
    ]
    assert all(row.sent_at is None and row.saved_at is None for row in (first, second))

    await ledger_notifications.deliver_notifications(db_session, datetime.now(UTC))
    assert sender.await_count == 2
    response = await client.get(ENERGY_API + "/notification-runs")
    assert response.status_code == 200
    after_send = {
        row.id: row
        for row in map(NotificationResponse.model_validate, response.json()["data"])
    }
    assert after_send[first.id].status == "sent"
    assert after_send[first.id].sent_at is not None
    assert after_send[second.id].status == "failed"
    assert after_send[second.id].sent_at is None
    response = await client.post(ENERGY_API + f"/notification-runs/{second.id}/retry")
    assert response.status_code == 200
    await ledger_notifications.deliver_notifications(db_session, datetime.now(UTC))
    assert sender.await_count == 3
    request1, request2, retry = [call.kwargs for call in sender.await_args_list]
    assert request1["uuid"] != request2["uuid"]
    assert request2 == retry

    @asynccontextmanager
    async def callback_session():
        yield db_session

    monkeypatch.setattr(entry_cards, "async_session_factory", callback_session)
    monkeypatch.setattr(db_session, "commit", AsyncMock(side_effect=db_session.flush))

    async def submit_card(content, message_id):
        elements = loads(content)["body"]["elements"]
        assert len(elements) == 2
        fields = elements[1]["elements"]
        return await entry_cards.handle_entry_card_action(
            {
                "schema": "2.0",
                "header": {"app_id": definition.app_id},
                "event": {
                    "context": {"open_message_id": message_id},
                    "action": {
                        "value": fields[-1]["behaviors"][0]["value"],
                        "form_value": {field["name"]: "7.5" for field in fields[:-1]},
                    },
                    "operator": {"user_id": FEISHU_USER},
                },
            }
        )

    rejected = await submit_card(request2["content"], "om_part1")
    assert rejected["toast"]["type"] == "error"
    accepted = await submit_card(request2["content"], "om_part2")
    assert accepted["toast"]["type"] == "success"
    await entry_cards.apply_entry_card_submissions(db_session, definition)
    written = select(EnergyReading).where(EnergyReading.updated_by == manager.id)
    assert len((await db_session.scalars(written)).all()) == 1
    accepted = await submit_card(request1["content"], "om_part1")
    assert accepted["toast"]["type"] == "success"
    repeated = await submit_card(request1["content"], "om_part1")
    assert repeated["toast"]["type"] == "info"
    await entry_cards.apply_entry_card_submissions(db_session, definition)
    readings = (await db_session.scalars(written)).all()
    assert len(readings) == 3 and len({row.point_id for row in readings}) == 3
    assert all(
        row.value == Decimal("7.5") and row.source == "feishu" for row in readings
    )
    await ledger_notifications.deliver_notification_receipts(
        db_session, datetime.now(UTC)
    )
    assert {call.kwargs["message_id"] for call in update.await_args_list} == {
        "om_part1",
        "om_part2",
    }
    assert all(
        "open_url" not in call.kwargs["content"] for call in update.await_args_list
    )
    await db_session.flush()
    response = await client.get(ENERGY_API + "/notification-runs")
    assert response.status_code == 200
    after_save = {
        row.id: row
        for row in map(NotificationResponse.model_validate, response.json()["data"])
    }
    assert after_save[first.id].sent_at == after_send[first.id].sent_at
    for row in (after_save[first.id], after_save[second.id]):
        assert row.status == "completed"
        assert row.sent_at is not None and row.saved_at is not None
        assert row.sent_at <= row.saved_at


@pytest.mark.asyncio
async def test_dated_default_field_submission_writes_only_the_selected_month(
    card_client, db_session
):
    client, manager, *_ = card_client
    day = date(2024, 2, 29)
    dataset = "饮用水码"
    response = await client.get(
        f"{ENERGY_API}/entry-card-settings", params={"reading_date": day.isoformat()}
    )
    assert response.status_code == 200
    field = response.json()["data"]["field_options"][dataset][0]
    response = await client.post(
        f"{ENERGY_API}/entry-card-sends",
        json={
            "dataset": dataset,
            "reading_date": day.isoformat(),
            "assignments": [
                {"recipient_id": str(manager.id), "point_ids": [field["point_id"]]}
            ],
        },
    )
    assert response.status_code == 200
    queued = EntryCardSendResponse.model_validate(response.json()["data"])
    run = await db_session.get(EnergyNotificationRun, queued.id)
    assert run is not None
    assert await entry_cards.prepare_entry_card(db_session, run, BOT)
    card = EntryCardRun.model_validate(run.definition)
    assert card.workbook_mode and len(card.fields) == 1
    card.values = entry_cards._submission(card, {next(iter(card.fields)): "7"})
    run.status, run.definition = "received", card.model_dump(mode="json")
    await db_session.flush()
    await entry_cards.apply_entry_card_submissions(db_session, BOT)
    assert run.status == "completed"
    lines = EntryCardRun.model_validate(run.definition).receipt_lines
    assert len(lines) == 1 and field["name"] in lines[0] and "：7" in lines[0]
    assert "原表数值单位" not in lines[0] and "待确认" not in lines[0]
    for month, expected in [(2, "7"), (3, None)]:
        report = await client.get(
            f"{ENERGY_API}/reporting/workbook",
            headers={"X-Dazah-Page-Key": "energy:reports"},
            params={"year": day.year, "month": month, "dataset": dataset},
        )
        assert report.status_code == 200
        cells = report.json()["data"]["rows"][day.day - 1]["cells"]
        assert cells[str(field["column"])]["value"] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fault,expected",
    [
        (ReadTimeout("lost"), "unknown"),
        (ConnectTimeout("offline"), "retry"),
        (FeishuMessageSendResult(ok=True, code=0), "unknown"),
        (asyncio.CancelledError(), "sending"),
    ],
)
async def test_uncertain_dispatch(
    card_client, db_session, monkeypatch, fault, expected
):
    client, manager, *_ = card_client
    url = ENERGY_API + "/entry-card-sends"
    body = {
        "request_id": str(uuid4()),
        "dataset": "电量",
        "reading_date": str(READING_DAY),
        "recipient_id": str(manager.id),
    }
    first = await client.post(url, json=body)
    assert first.status_code == 200
    key = first.json()["data"]["id"]
    assert (await client.post(url, json=body)).json()["data"]["id"] == key
    assert (
        await client.post(url, json={**body, "dataset": "蒸汽码"})
    ).status_code == 409
    commit = AsyncMock(side_effect=db_session.flush)
    monkeypatch.setattr(db_session, "commit", commit)
    monkeypatch.setattr(ledger_notifications, "decrypt_secret", lambda _: "fixture")
    monkeypatch.setattr(
        ledger_notifications.FeishuAuth,
        "get_tenant_access_token",
        AsyncMock(return_value="fixture"),
    )
    sender = AsyncMock(side_effect=[fault])
    monkeypatch.setattr(ledger_notifications, "send_feishu_message", sender)
    now = datetime.now(UTC)
    try:
        await ledger_notifications.deliver_notifications(db_session, now)
    except asyncio.CancelledError:
        assert expected == "sending"
    assert commit.await_count >= 1
    run = (await db_session.scalars(select(EnergyNotificationRun))).one()
    assert run.status == expected
    if expected == "retry":
        assert run.next_attempt_at > now
        return
    await ledger_notifications.deliver_notifications(
        db_session, now + timedelta(minutes=10)
    )
    sender.assert_awaited_once()
    assert run.status == "unknown"
    if isinstance(fault, ReadTimeout):
        data = EntryCardRun.model_validate(run.definition)

        @asynccontextmanager
        async def session():
            yield db_session

        monkeypatch.setattr(entry_cards, "async_session_factory", session)
        value = {
            "module": "entry_card",
            "card_revision": 2,
            "run_id": key,
            "ref": "invalid",
        }
        payload = {
            "schema": "2.0",
            "header": {"app_id": BOT.app_id},
            "event": {
                "context": {"open_message_id": "om_recovered"},
                "operator": {"user_id": FEISHU_USER},
                "action": {"value": value, "form_value": {"reading_1": "25"}},
            },
        }
        assert (await entry_cards.handle_entry_card_action(payload))["toast"][
            "type"
        ] == "error"
        value["ref"] = str(data.callback_ref)
        assert (await entry_cards.handle_entry_card_action(payload))["toast"][
            "type"
        ] == "success"
        assert run.status == "received" and run.message_id == "om_recovered"
        monkeypatch.setattr(
            entry_cards, "entry_actor", AsyncMock(side_effect=TimeoutError)
        )
        for _ in range(3):
            run.next_attempt_at = None
            await db_session.flush()
            await entry_cards.apply_entry_card_submissions(db_session, BOT)
        assert run.status == "submission_failed" and run.definition["values"]
        retry = f"{ENERGY_API}/notification-runs/{key}/retry"
        assert (
            await client.post(retry, json={"action": "save", "reason": "数据库已恢复"})
        ).status_code == 200
        assert run.status == "received"
        sender.assert_awaited_once()
        return
    retry = f"{ENERGY_API}/notification-runs/{key}/retry"
    assert (await client.post(retry)).status_code == 409
    review = {"action": "resend", "reason": "已与收件人确认未收到"}
    assert (await client.post(retry, json=review)).status_code == 200
    assert (await client.post(retry, json=review)).status_code == 409
    assert run.status == "pending"


@pytest.mark.asyncio
async def test_receive_timeout_never_claims_success(monkeypatch):
    monkeypatch.setattr(
        entry_cards, "_receive_action", AsyncMock(side_effect=TimeoutError)
    )
    reply = await entry_cards.handle_entry_card_action({})
    assert reply["toast"]["type"] == "error"
    assert "未确认" in reply["toast"]["content"]
