from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.modules.equipment.api import sync_overview as sync


@pytest.mark.asyncio
@pytest.mark.parametrize("inspection", [True, False])
async def test_scoped_workshop_sync(monkeypatch, inspection):
    shops = [
        SimpleNamespace(code=i, name=i)
        for i in ("101", "102", "103", "104", "105", "106")
    ]
    monkeypatch.setattr(sync.workshop, "list_enabled", AsyncMock(return_value=shops))
    db = AsyncMock()
    db.execute.return_value = Mock(
        all=Mock(
            return_value=[("101", True), ("102", False), ("104", True), ("105", True)]
        )
    )
    if inspection:
        db.scalars.return_value = [
            sync.EquipmentInspectionFeishuSyncState(
                workshop_code="101",
                table_key=k,
                last_status=s,
                last_message="WrongTableId private",
            )
            for k, s in [
                ("today", "success"),
                ("devices", "failed"),
                ("history", "success"),
            ]
        ] + [
            sync.EquipmentInspectionFeishuSyncState(
                workshop_code="105", table_key="today", last_status="success"
            )
        ]
    else:
        db.scalars.return_value = [
            sync.RepairSyncState(
                workshop_code="101",
                last_status="failed",
                last_message="1254004 private",
            ),
            sync.RepairSyncState(
                workshop_code="105", last_status="success", total_rows=5
            ),
        ]
    db.scalars.side_effect = [db.scalars.return_value, [], []]
    token = sync.current_page_visible_sections.set(["101", "102", "103", "104", "105"])
    try:
        result = await (
            sync.inspection_overview(db)
            if inspection
            else sync.maintenance_overview(db)
        )
        assert [s.state for s in result.data] == [
            "failed",
            "disabled",
            "missing",
            "configured",
            "partial" if inspection else "success",
        ]
        assert "找不到数据表" in result.data[0].issue
        assert "private" not in result.model_dump_json()
        sync.current_page_visible_sections.set([])
        assert await sync._sources(db, inspection=inspection) == []
    finally:
        sync.current_page_visible_sections.reset(token)


@pytest.mark.asyncio
@pytest.mark.parametrize("inspection", [True, False])
async def test_equipment_policy_per_workshop(db_session, monkeypatch, inspection):
    from app.core.exceptions import ForbiddenException

    source = sync.FeishuSyncSource(
        category="车间",
        code="101-1",
        name="车间",
        state="configured",
        cadence="",
        minutes=5,
        automatic=True,
    )
    monkeypatch.setattr(sync, "_sources", AsyncMock(return_value=[source]))
    change = sync.set_inspection if inspection else sync.set_repair
    body = sync.SyncChange(enabled=False)
    token = sync.current_page_visible_sections.set(["101-1"])
    try:
        with pytest.raises(ForbiddenException):
            await change("101-1", body, db_session)
    finally:
        sync.current_page_visible_sections.reset(token)
    with pytest.raises(ForbiddenException):
        await change("102", body, db_session)
    assert (await change("101-1", body, db_session)).data
    key = "equipment:" + ("inspection" if inspection else "maintenance") + ":101-1"
    await sync.control.enrich(db_session, {key: source})
    assert not source.automatic and source.history[0].label == "策略修改"


@pytest.mark.asyncio
@pytest.mark.parametrize("group", ["maintenance", "inspection"])
async def test_mirror_override_dispatch_and_skip_inactive(monkeypatch, group):
    from contextlib import nullcontext

    from app.modules.equipment import scheduled
    from app.modules.equipment.service import repair_ledger, workshop

    db = AsyncMock()
    task = scheduled.EquipmentSyncOverrides()
    key = f"equipment:{group}:103"
    log = SimpleNamespace(success=True)
    guard = Mock(return_value=nullcontext(log))
    monkeypatch.setattr(sync.control, "executing", guard)
    monkeypatch.setattr(
        workshop, "list_enabled", AsyncMock(return_value=[SimpleNamespace(code="103")])
    )
    enabled = AsyncMock(return_value=False)
    monkeypatch.setattr(repair_ledger, "is_sync_enabled", enabled)
    monkeypatch.setattr(scheduled.feishu_config, "is_mirror_enabled", enabled)
    sync_repair = AsyncMock(return_value={"103": {"total": 7}})
    sync_inspection = AsyncMock(return_value={"today": {"total": 7}})
    monkeypatch.setattr(repair_ledger, "sync_enabled", sync_repair)
    monkeypatch.setattr(scheduled.mirror, "sync_all", sync_inspection)
    await task.execute_one(db, key)
    guard.assert_not_called()
    enabled.return_value = True
    await task.execute_one(db, key)
    guard.assert_called_once_with(key, sync.control.CUSTOM)
    assert log.rows == 7
    if group == "maintenance":
        sync_repair.assert_awaited_once_with(db, "103")
        sync_inspection.assert_not_called()
    else:
        sync_inspection.assert_awaited_once_with(db, "103", incremental=True)
        sync_repair.assert_not_called()
    guard.side_effect = RuntimeError
    with pytest.raises(RuntimeError):
        await task.execute_one(db, key)
    db.rollback.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "group,prefix", [("maintenance", "repair"), ("inspection", "inspection/feishu")]
)
async def test_policy_http_requires_authorized_equipment_page(
    monkeypatch, group, prefix
):
    from uuid import uuid4

    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from app.api.router import api_router
    from app.platform.identity import deps
    from app.platform.identity.page_permissions import PagePermissionService
    from app.platform.identity.schemas import EffectivePageGrantOut, PageDataScopeInput

    page = f"equipment:{group}"
    actor = SimpleNamespace(id=uuid4(), name="测试", role="user")
    grant = EffectivePageGrantOut(
        page_key=page,
        module_code="equipment",
        permissions=["access", "query", "operate"],
        sensitive_actions=["sync_config"],
        data_scope=PageDataScopeInput(scope_type="all"),
        source="user",
    )
    monkeypatch.setattr(
        PagePermissionService, "effective_grants", AsyncMock(return_value=[grant])
    )
    row = sync.FeishuSyncSource(
        category="车间",
        code="103",
        name="车间",
        state="configured",
        cadence="",
        automatic=True,
        minutes=30,
    )
    monkeypatch.setattr(sync, "_sources", AsyncMock(return_value=[row]))
    save = AsyncMock()
    monkeypatch.setattr(sync.control, "change", save)
    app = FastAPI()
    app.include_router(api_router, prefix="/api/v1")
    app.dependency_overrides.update(
        {
            sync.get_db: lambda: None,
            deps.get_current_user: lambda: actor,
            deps.get_settings: lambda: SimpleNamespace(
                effective_module_access_mode="roles"
            ),
        }
    )
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-Dazah-Page-Key": page},
    ) as client:
        path = f"/api/v1/equipment/{prefix}/sync-policy/103"
        assert (await client.put(path, json={"minutes": 15})).status_code == 200
        save.assert_awaited_once_with(
            None, page + ":103", row, sync.SyncChange(minutes=15)
        )
        grant.visible_sections = ["103"]
        assert (await client.put(path, json={"enabled": False})).status_code == 403
        grant.visible_sections = None
        grant.sensitive_actions = []
        assert (await client.put(path, json={"enabled": False})).status_code == 403
        save.assert_awaited_once()
