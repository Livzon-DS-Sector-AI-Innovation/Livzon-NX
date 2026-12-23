from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from httpx import ASGITransport, AsyncClient

from app.modules.production import sync_overview as sync
from tests.modules.production.test_page_permission_acceptance import acceptance_app


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("page", "sections", "scope", "expected"),
    [
        ("production:plan:scheduling", ["DR"], "all", ["DR"]),
        ("production:plan:scheduling", [], "all", []),
        ("production:overview", ["LV", "MV"], "production_extraction", []),
        ("production:overview", ["MV"], "production_fermentation", ["MV"]),
        ("production:overview", ["FL"], "all", ["FL"]),
        ("production:batches:workshop-103:ws103-phenylalanine", None, "all", ["FA"]),
        ("production:plan:sales-plan", None, "all", ["plan", "sales"]),
        ("production:batches:workshop-101-1", None, "all", ["DR", "LN"]),
    ],
)
async def test_scoped_sources(monkeypatch, page, sections, scope, expected):
    app, session = acceptance_app(
        sync.router, monkeypatch, page, scope_type=scope, visible_sections=sections
    )
    session.execute.return_value.first.return_value = None
    session.scalars = AsyncMock(return_value=[])
    monkeypatch.setattr(sync.book, "_setting", AsyncMock(return_value=None))
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        url = "/api/v1/production/feishu/sync-overview"
        response = await client.get(url, headers={"X-Dazah-Page-Key": page})
        assert response.status_code == 200
        sources = response.json()["data"]
        assert [s["code"] for s in sources] == expected
        assert all(s["state"] == "missing" for s in sources)
        denied = await client.get(
            url, headers={"X-Dazah-Page-Key": "production:anomalies"}
        )
        assert denied.status_code == 403


@pytest.mark.asyncio
async def test_configured_without_proof_is_not_success():
    db = AsyncMock()
    db.execute.return_value = Mock(
        first=Mock(
            return_value=SimpleNamespace(
                id=None, is_active=True, updated_at=sync.Config.updated_at
            )
        )
    )
    db.scalars.return_value = []
    source = await sync._connection(db, "菌种培养", "DR", "多拉菌素", "seed_culture")
    assert source.state == "configured" and not source.records


@pytest.mark.asyncio
async def test_workbook_latest_failure_is_sanitized(monkeypatch):
    stored = SimpleNamespace(value="{}", id=None)
    monkeypatch.setattr(sync.book, "_setting", AsyncMock(return_value=stored))
    monkeypatch.setattr(
        sync.book,
        "_Connection",
        Mock(model_validate_json=Mock(return_value=SimpleNamespace(auto_sync=True))),
    )
    monkeypatch.setattr(
        sync.book, "_resource", AsyncMock(return_value=SimpleNamespace(id=None))
    )
    run = SimpleNamespace(
        trigger="scheduled",
        completed_at=None,
        outcome="failed",
        error="表头 confidential",
        row_count=0,
    )
    prior = SimpleNamespace(
        trigger="manual",
        completed_at=None,
        outcome="unchanged",
        error=None,
        row_count=7,
    )
    monkeypatch.setattr(sync, "recent_runs", AsyncMock(return_value=[run, prior]))
    source = await sync._workbook(AsyncMock(), "MV", sync.MV_WORKBOOK)
    assert source.state == "failed" and source.records[1].rows == 7
    assert "confidential" not in source.model_dump_json()


@pytest.mark.asyncio
@pytest.mark.parametrize("schedule", [True, False])
async def test_write_and_read_policy_only_in_authorized_scope(
    monkeypatch, db_session, schedule
):
    page = (
        "production:plan:scheduling"
        if schedule
        else "production:batches:workshop-101-1"
    )
    path = "schedule" if schedule else "sync-overview"
    app, _ = acceptance_app(
        sync.router, monkeypatch, page, actions=["sync_config"], visible_sections=["DR"]
    )
    app.dependency_overrides[sync.get_db] = lambda: db_session

    async def connection(_db, category, code, name, target):
        return sync.FeishuSyncSource(
            category=category,
            code=code,
            name=name,
            cadence="",
            minutes=10,
            state="configured",
        )

    monkeypatch.setattr(sync, "_connection", connection)
    run = AsyncMock(return_value="排产内容无变化，未重复存档")
    monkeypatch.setattr(sync, "execute_source", run)
    url = "/api/v1/production/feishu/"
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-Dazah-Page-Key": page},
    ) as client:
        policy = url + path + "/DR/policy"
        assert (await client.put(policy, json={"daily_at": "25:00"})).status_code == 422
        assert (
            await client.put(policy.replace("DR", "LN"), json={"enabled": True})
        ).status_code == 403
        assert (
            await client.put(policy, json={"enabled": True, "daily_at": "08:30"})
        ).status_code == 200
        row = (await client.get(url + "sync-overview")).json()["data"][0]
        assert row["automatic"] and row["daily_at"] == "08:30" and row["next_due"]
        assert row["history"][0]["label"] == "策略修改"
        assert (await client.post(url + path + "/LN/run")).status_code == 403
        response = await client.post(url + path + "/DR/run")
        assert response.status_code == 200
        assert response.json()["data"] is True
        if schedule:
            assert response.json()["message"] == "排产内容无变化，未重复存档"
        run.assert_awaited_once_with(
            db_session,
            "production:" + ("schedule" if schedule else "seed") + ":DR",
            sync.control.MANUAL,
        )


@pytest.mark.asyncio
async def test_schedule_manual_sync_does_not_grant_policy(monkeypatch):
    page = "production:plan:scheduling"
    app, _ = acceptance_app(sync.router, monkeypatch, page, visible_sections=["DR"])
    source = sync.FeishuSyncSource(
        category="排产", code="DR", name="多拉菌素", state="configured", cadence=""
    )
    monkeypatch.setattr(sync, "production_sources", AsyncMock(return_value=[source]))
    run = AsyncMock(return_value=None)
    monkeypatch.setattr(sync, "execute_source", run)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-Dazah-Page-Key": page},
    ) as client:
        url = "/api/v1/production/feishu/schedule/DR/"
        assert (
            await client.put(url + "policy", json={"enabled": False})
        ).status_code == 403
        assert (await client.post(url + "run")).status_code == 200
        run.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "group,code,handler",
    [
        ("ledger", "MC", "mc"),
        ("ledger", "FA", "fa"),
        ("ledger", "DR", "normal"),
        ("seed", "DR", "normal"),
        ("seed", "LN", "normal"),
        ("schedule", "DR", "normal"),
        ("plan", "sales", "normal"),
        ("plan", "plan", "normal"),
        ("board", "FL", "normal"),
        ("book", "LV", "book"),
        ("book", "MV", "book"),
        ("book", "FA", "book"),
    ],
)
async def test_timer_dispatches_exactly_one_source(monkeypatch, group, code, handler):
    from contextlib import nullcontext

    from app.modules.production import (
        fa_feishu_scheduler,
        mc_feishu_sheets_sync,
        production_plan_service,
        scheduled,
    )

    db = AsyncMock()
    log = SimpleNamespace(success=True)
    guard = Mock(return_value=nullcontext(log))
    monkeypatch.setattr(sync.control, "executing", guard)
    mocks = {}
    for key, mod, name in (
        ("mc", mc_feishu_sheets_sync, "run_mc_sync"),
        ("fa", fa_feishu_scheduler, "run_fa_sync"),
        ("normal", production_plan_service, "sync_config_by_target"),
        ("book", sync.book, "refresh_source"),
    ):
        mocks[key] = AsyncMock(
            return_value=SimpleNamespace(rows=[1]) if key == "book" else {"count": 1}
        )
        monkeypatch.setattr(mod, name, mocks[key])
    key = sync.origin(group, code)
    await scheduled.ProductionSyncOverrides().execute_one(db, key)
    guard.assert_called_once_with(key, sync.control.CUSTOM)
    assert log.rows == 1
    assert [name for name, func in mocks.items() if func.called] == [handler]
    if handler == "book":
        assert mocks[handler].await_args.kwargs["scheduled"]
        assert (
            mocks[handler]
            .await_args.args[1]
            .setting_key.lower()
            .startswith(code.lower())
        )
    else:
        db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_timer_failure_rolls_back_for_next_source(monkeypatch):
    from app.modules.production import scheduled

    db = AsyncMock()
    monkeypatch.setattr(sync, "execute_source", AsyncMock(side_effect=RuntimeError))
    with pytest.raises(RuntimeError):
        await scheduled.ProductionSyncOverrides().execute_one(
            db, "production:ledger:DR"
        )
    db.rollback.assert_awaited_once()
