from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.modules.energy import entry_card_schedule as schedule
from app.modules.energy import ledger_api
from app.modules.energy.ledger_schemas import EntryCardFieldOption, EntryCardSettings


@pytest.mark.asyncio
async def test_calendar_overrides_daily_dispatch_and_restores_selected_days(
    monkeypatch,
):
    default, substitute, point = uuid4(), uuid4(), uuid4()
    row = SimpleNamespace(definition={})
    service = SimpleNamespace(
        actor_id=default,
        db=AsyncMock(),
        repo=AsyncMock(),
        require_manager=AsyncMock(),
        revision=Mock(),
    )
    monkeypatch.setattr(schedule, "_settings_row", AsyncMock(return_value=row))
    monkeypatch.setattr(schedule, "entry_actor", AsyncMock(return_value=object()))
    monkeypatch.setattr(
        schedule, "list_active_user_options", AsyncMock(return_value=[])
    )
    monkeypatch.setattr(schedule, "source_fields", AsyncMock(return_value=[]))
    edits = AsyncMock()
    monkeypatch.setattr(schedule.EnergyWorkbookService, "edits", edits)
    field = EntryCardFieldOption(point_id=point, name="东区", unit="kWh")
    monkeypatch.setattr(
        schedule,
        "entry_card_source",
        AsyncMock(return_value=SimpleNamespace(options={1: field})),
    )
    api = FastAPI()
    api.include_router(ledger_api.router)
    api.dependency_overrides[ledger_api.ledger_service] = lambda: service
    path = "/entry-card-settings"
    daily = {"dataset": "电量", "recipient_id": str(default), "send_time": "08:00"}
    custom = {
        "dataset": "电量",
        "assignments": [{"recipient_id": str(substitute), "point_ids": [str(point)]}],
        "send_time": "09:30",
        "previous_day": True,
    }
    days = ["2099-01-01", "2099-01-03"]
    async with AsyncClient(
        transport=ASGITransport(app=api), base_url="http://test"
    ) as client:
        assert (
            await client.put(path, json={"version": 0, "schedules": [daily]})
        ).status_code == 200
        patch = {"version": 1, "schedules": [custom], "send_dates": days}
        for invalid in [[days[0]] * 2, [days[0], "2099-02-01"], ["2001-01-01"]]:
            assert (
                await client.put(path, json={**patch, "send_dates": invalid})
            ).status_code == 422
        wrong = {
            **custom,
            "assignments": [
                {"recipient_id": str(substitute), "point_ids": [str(uuid4())]}
            ],
        }
        bad = await client.put(path, json={**patch, "schedules": [wrong]})
        assert bad.status_code == 422
        assert bad.json()["detail"]["error_code"] == "ENERGY_ENTRY_CARD_FIELDS_INVALID"
        today = datetime.now(schedule.SHANGHAI).date().isoformat()
        service.db.scalar.return_value = uuid4()
        claimed = await client.put(path, json={**patch, "send_dates": [today]})
        assert claimed.status_code == 409
        assert (
            claimed.json()["detail"]["error_code"] == "ENERGY_ENTRY_CARD_ALREADY_QUEUED"
        )
        service.db.scalar.return_value = None
        late = await client.put(
            path,
            json={
                **patch,
                "send_dates": [today],
                "schedules": [{**custom, "send_time": "00:00"}],
            },
        )
        assert late.status_code == 422
        assert late.json()["detail"]["error_code"] == "ENERGY_ENTRY_CARD_TIME_PAST"
        edits.reset_mock()
        saved = await client.put(path, json=patch)
        assert saved.status_code == 200
        edits.assert_any_await(2098, 12)
        edits.assert_any_await(2099, 1)
        settings = EntryCardSettings.model_validate(saved.json()["data"])
        assert settings.schedules[0].recipient_id == default
        assert [str(plan.send_date) for plan in settings.dated_schedules] == days
        assert (await client.put(path, json=patch)).status_code == 409
        bot = SimpleNamespace(definition={"enabled": True, "app_id": "test"})
        monkeypatch.setattr(schedule, "bot_config", AsyncMock(return_value=bot))
        enqueue = AsyncMock()
        monkeypatch.setattr(schedule, "_enqueue", enqueue)
        for day, hour in [(1, 8), (1, 10), (2, 10)]:
            await schedule.queue_daily_entry_cards(
                service.db, datetime(2099, 1, day, hour, tzinfo=schedule.SHANGHAI)
            )
        first, second = [call.args[1] for call in enqueue.await_args_list]
        assert (first.target, first.point_ids, first.reading_date) == (
            substitute,
            [point],
            date(2098, 12, 31),
        )
        assert second.target == default and second.point_ids is None
        restored = await client.put(
            path,
            json={
                **patch,
                "version": 2,
                "send_dates": days[:1],
                "restore_default": True,
            },
        )
        assert restored.status_code == 200
        assert [
            item["send_date"] for item in restored.json()["data"]["dated_schedules"]
        ] == days[1:]
        assert service.revision.call_count == 3
        template = {"action": "save", "field_month": days[0], "name": "早班"}
        draft = {"version": 3, "schedules": [custom], "template": template}
        assert (
            await client.put(path, json={**draft, "send_dates": days})
        ).status_code == 422
        assert (
            await client.put(path, json={**draft, "schedules": [wrong]})
        ).status_code == 422
        created = await client.put(path, json=draft)
        assert created.status_code == 200
        data = created.json()["data"]
        assert data["templates"][0]["schedule"]["assignments"] == custom["assignments"]
        assert data["schedules"] == restored.json()["data"]["schedules"]
        assert data["dated_schedules"] == restored.json()["data"]["dated_schedules"]
        assert (await client.put(path, json=draft)).status_code == 409
        applied = await client.put(
            path,
            json={
                "version": 4,
                "send_dates": days[:1],
                "schedules": [data["templates"][0]["schedule"]],
            },
        )
        assert applied.status_code == 200
        changed = await client.put(
            path, json={**draft, "version": 5, "schedules": [daily]}
        )
        assert changed.status_code == 200
        assert len(changed.json()["data"]["templates"]) == 1
        removed = await client.put(
            path,
            json={**draft, "version": 6, "template": {**template, "action": "delete"}},
        )
        assert removed.status_code == 200
        assert removed.json()["data"]["templates"] == []
        assert (
            removed.json()["data"]["dated_schedules"]
            == applied.json()["data"]["dated_schedules"]
        )
        assert service.revision.call_count == 7

        empty = {
            "dataset": "电量",
            "send_time": None,
            "recipient_id": None,
            "assignments": [],
        }
        clear = {**patch, "version": 7, "send_dates": days[:1]}
        for incomplete in [
            {"dataset": "电量"},
            {**empty, "send_time": "08:00"},
            {**daily, "send_time": None},
        ]:
            invalid_plan = await client.put(
                path, json={**clear, "schedules": [incomplete]}
            )
            assert invalid_plan.status_code == 422
            assert invalid_plan.json()["detail"]
        stopped = await client.put(path, json={**clear, "schedules": [empty]})
        assert stopped.status_code == 200
        result = EntryCardSettings.model_validate(stopped.json()["data"])
        assert result.schedules[0].recipient_id == default
        overrides = {str(item.send_date): item for item in result.dated_schedules}
        assert overrides[days[0]].send_time is None
        assert overrides[days[1]].assignments[0].recipient_id == substitute
        enqueue.reset_mock()
        for day in (1, 2, 3):
            await schedule.queue_daily_entry_cards(
                service.db, datetime(2099, 1, day, 10, tzinfo=schedule.SHANGHAI)
            )
        assert [call.args[1].target for call in enqueue.await_args_list] == [
            default,
            substitute,
        ]


@pytest.mark.asyncio
async def test_calendar_counts_only_saved_cards_and_checks_requested_month():
    db = AsyncMock()
    db.execute.return_value = SimpleNamespace(
        tuples=lambda: [
            ("2026-12-01", "completed", 2),
            ("2026-12-01", "sent", 1),
            ("2026-12-02", "completed", 3),
            ("2026-12-03", "failed", 1),
            ("2026-12-03", "submission_failed", 1),
            ("2026-12-03", "retry", 1),
            ("2026-12-03", "received", 1),
        ]
    )
    api = FastAPI()
    api.include_router(ledger_api.router)
    service = schedule.EnergyLedgerService(db)
    api.dependency_overrides[ledger_api.ledger_service] = lambda: service
    params = {"dataset": "电量", "year": 2026, "month": 12}
    path = "/entry-card-calendar"
    async with AsyncClient(
        transport=ASGITransport(app=api), base_url="http://test"
    ) as client:
        for invalid in [{"month": 13}, {"year": 1999}, {"dataset": "其他"}]:
            assert (
                await client.get(path, params={**params, **invalid})
            ).status_code == 422
        db.execute.assert_not_awaited()
        response = await client.get(path, params=params)
        assert response.status_code == 200
        assert response.json()["data"] == [
            {
                "send_date": "2026-12-01",
                "total": 3,
                "completed": 2,
                "failed": 0,
                "pending": 0,
            },
            {
                "send_date": "2026-12-02",
                "total": 3,
                "completed": 3,
                "failed": 0,
                "pending": 0,
            },
            {
                "send_date": "2026-12-03",
                "total": 4,
                "completed": 0,
                "failed": 2,
                "pending": 1,
            },
        ]
        statement = db.execute.await_args.args[0]
        values = statement.compile().params.values()
        assert (
            "entry-card:2026-12-%" in values and "电量" in values and "daily" in values
        )
