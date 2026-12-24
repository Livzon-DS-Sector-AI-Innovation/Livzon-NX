from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

from app.api.router import api_router
from app.core.database import get_db
from app.core.exceptions import AppException
from app.main import app_exception_handler
from app.modules.equipment.api import equipment as equipment_api
from app.modules.equipment.service import work_order_image
from app.platform.identity import deps, page_permissions
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.schemas import (
    EffectivePageGrantOut,
    PageDataScopeInput,
    PageGrantInput,
)


@pytest.mark.asyncio
async def test_maintenance_does_not_offer_inert_department_grants(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(page_permissions, "_workshop_scope_options", None)
    service = PagePermissionService()
    page = "equipment:maintenance"
    (definition,) = await service._definitions(None, {page})
    assert definition.supported_scope_types == ["not_applicable", "all"]
    for scope in (
        PageDataScopeInput(scope_type="department_tree"),
        PageDataScopeInput(scope_type="departments", department_ids=["dept"]),
    ):
        with pytest.raises(HTTPException, match="不支持数据范围"):
            service.normalize_inputs(
                [
                    PageGrantInput(
                        page_key=page, permissions=["query"], data_scope=scope
                    )
                ],
                allow_inherit=False,
            )


@pytest.mark.asyncio
async def test_workshop_permission_catalog_and_save_use_registered_codes(monkeypatch):
    page = "equipment:assets"
    options = {"201-1": "201一车间", "201-2": "201二车间"}
    monkeypatch.setattr(
        page_permissions, "_workshop_scope_options", AsyncMock(return_value=options)
    )
    repo = SimpleNamespace(
        active_page_keys=AsyncMock(return_value={page}),
        existing_department_ids=AsyncMock(return_value=set()),
    )
    service = PagePermissionService(repo)
    catalog = await service._definitions(None, {page})
    assert catalog[0].workshop_scope_options == options
    grants = service.normalize_inputs(
        [PageGrantInput(
            page_key=page, permissions=["query"],
            data_scope=PageDataScopeInput(scope_type="not_applicable"),
            visible_sections=["201-2", "201-1", "201-2"],
        )],
        allow_inherit=False,
    )
    await service.validate_department_ids(None, grants=grants)
    assert grants[0]["visible_sections"] == ["201-1", "201-2"]
    original = {**grants[0], "visible_sections": None}
    assert service.history_changes([original], grants)[0].kind == "restrict"
    grants[0]["visible_sections"] = ["unknown"]
    with pytest.raises(HTTPException, match="不存在的设备车间"):
        await service.validate_department_ids(None, grants=grants)


@pytest.mark.asyncio
async def test_asset_routes_check_list_upload_and_archive_workshops(monkeypatch):
    page = "equipment:assets"
    actor = SimpleNamespace(id=uuid4(), role="user")
    grant = EffectivePageGrantOut(
        page_key=page, module_code="equipment",
        permissions=["access", "query", "operate"],
        sensitive_actions=["delete", "bulk_import", "sensitive_export"],
        visible_sections=["201-1"],
        data_scope=PageDataScopeInput(scope_type="not_applicable"),
        source="user",
    )
    monkeypatch.setattr(
        PagePermissionService, "effective_grants", AsyncMock(return_value=[grant])
    )
    list_assets = AsyncMock(return_value=([], 0))
    monkeypatch.setattr(equipment_api.service, "get_equipments", list_assets)
    outside = SimpleNamespace(workshop_code="201-2", created_by=None)
    load_archive = AsyncMock(return_value=outside)
    archives = equipment_api.equipment_ledger_archive
    monkeypatch.setattr(archives, "get_archive", load_archive)
    delete = AsyncMock()
    monkeypatch.setattr(archives, "delete_archive", delete)
    inspect_upload = AsyncMock()
    monkeypatch.setattr(equipment_api, "validate_upload_metadata", inspect_upload)
    work_order = AsyncMock(
        return_value=SimpleNamespace(equipment=SimpleNamespace(workshop_code="201-2"))
    )
    monkeypatch.setattr(work_order_image.repo, "get_work_order_by_id", work_order)
    get_images = AsyncMock()
    monkeypatch.setattr(work_order_image.repo, "get_images_by_work_order", get_images)
    test_app = FastAPI()
    test_app.add_exception_handler(AppException, app_exception_handler)
    test_app.include_router(api_router, prefix="/api/v1")
    test_app.dependency_overrides.update({
        get_db: lambda: None,
        deps.get_current_user: lambda: actor,
        deps.get_settings: lambda: SimpleNamespace(effective_module_access_mode="all"),
    })
    headers = {"X-Dazah-Page-Key": page}
    root = "/api/v1/equipment/equipments"
    async with AsyncClient(
        transport=ASGITransport(app=test_app), base_url="http://test"
    ) as client:
        for params in ({}, {"workshop": "201-2"}):
            denied = await client.get(root, headers=headers, params=params)
            assert denied.status_code == 403
        list_assets.assert_not_awaited()
        allowed = await client.get(root, headers=headers, params={"workshop": "201-1"})
        assert (allowed.status_code, allowed.json()["data"]) == (200, [])
        assert list_assets.await_args.args[6] == "201-1"

        path = f"{root}/import-archives/{uuid4()}"
        for method, suffix in (("GET", ""), ("GET", "/file"), ("DELETE", "")):
            denied = await client.request(method, f"{path}{suffix}", headers=headers)
            assert denied.status_code == 403
        assert load_archive.await_count == 3
        delete.assert_not_awaited()

        denied = await client.post(
            f"{root}/import", headers=headers, data={"workshop": "201-2"},
            files={"file": ("ledger.xlsx", b"content")},
        )
        assert denied.status_code == 403
        inspect_upload.assert_not_called()

        order_id = uuid4()
        denied = await client.post(
            f"/api/v1/equipment/maintenance/work-orders/{order_id}/images",
            headers=headers, files={"files": ("record.png", b"image")},
        )
        assert denied.status_code == 403
        work_order.assert_awaited_once_with(None, order_id, for_update=True)
        get_images.assert_not_awaited()
        # Retired work-order pages cannot borrow a workshop console grant.
        response = await client.get("/api/v1/equipment/maintenance/work-orders")
        assert response.status_code == 403
