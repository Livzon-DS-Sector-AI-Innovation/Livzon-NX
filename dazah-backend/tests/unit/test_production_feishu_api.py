"""production_feishu_api 飞书配置 端点测试（SQL 全 mock）。"""

from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.production import production_feishu_api as api
from app.modules.production import production_plan_service as plans
from app.modules.production.schedule_feishu_sync import ScheduleFeishuSyncError
from app.platform.identity import deps
from app.platform.identity.data_scope import (
    current_page_key,
    current_page_visible_sections,
)
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.schemas import EffectivePageGrantOut, PageDataScopeInput
from app.shared import sync_control


@pytest.fixture
def manual_guard(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """手动同步的日志事务与接口会话相互独立。"""
    guard = MagicMock()
    monkeypatch.setattr(sync_control, "executing", guard)
    return guard


def _config_obj() -> Any:
    return SimpleNamespace(
        id="cfg-1",
        name="测试配置",
        product_name="霉酚酸",
        app_id="cli_1234",
        bitable_app_token="sptoken",
        table_id="tbl123",
        is_active=True,
        is_deleted=False,
        remark="备注",
        sync_target="production_plan",
        field_mapping={},
        sync_table_name="mc_crude",
        encrypted_app_secret="enc",
        app_secret="secret",
        created_at=datetime(2026, 8, 1),
        updated_at=datetime(2026, 8, 2),
    )


class _Scalars:
    def __init__(self, items: Any) -> None:
        self._items = items

    def all(self) -> Any:
        return self._items

    def first(self) -> Any:
        return self._items[0] if self._items else None


class _Result:
    def __init__(self, items: Any) -> None:
        self._s = _Scalars(items)

    def scalars(self) -> Any:
        return self._s


@pytest.mark.anyio
@pytest.mark.parametrize("use_link", [True, False])
@pytest.mark.parametrize("action", ["config", "test"])
async def test_wrong_schedule_sheet_keeps_existing_binding(
    monkeypatch: pytest.MonkeyPatch, use_link: bool, action: str
) -> None:
    config = _config_obj()
    config.product_name = "洛伐他汀"
    config.sync_target = "schedule_excel"
    session = AsyncMock(spec=AsyncSession)
    session.execute.return_value = _Result([config])
    session.scalar.return_value = config
    source = api.links.Source("", "sheets", "book", "fa")
    monkeypatch.setattr(api.links, "check_source", AsyncMock(return_value=source))
    monkeypatch.setattr(api, "decrypt_secret", lambda _: "fixture")
    monkeypatch.setattr(api, "encrypt_secret", lambda _: "encrypted-fixture")
    read_sheet = AsyncMock(
        return_value=[["2025年11月27日～2025年12月26日103车间FA450T罐排产"]]
    )
    monkeypatch.setattr(api, "read_text_sheet", read_sheet)
    monkeypatch.setattr(api, "ProductionFeishuClient", AsyncMock)
    body = api.ProductionFeishuConfigUpsert(
        product_name=config.product_name,
        sync_target=config.sync_target,
        app_id=config.app_id,
        app_secret="" if use_link else "fixture",
        source_url="https://example.feishu.cn/wiki/doc?sheet=fa" if use_link else "",
        bitable_app_token="doc" if use_link else "book",
        table_id="fa",
    )
    call = (
        api.upsert_schedule_feishu_config
        if action == "config"
        else api.test_schedule_feishu_config
    )
    with pytest.raises(HTTPException, match="苯丙氨酸.*洛伐他汀") as error:
        await call(body, session)
    assert error.value.status_code == 422
    assert read_sheet.await_args.kwargs["spreadsheet_token"] == "book"
    assert read_sheet.await_args.kwargs["sheet_id"] == "fa"
    assert config.table_id == "tbl123" and config.encrypted_app_secret == "enc"
    session.flush.assert_not_awaited()


@pytest.mark.anyio
async def test__config_to_dict() -> Any:
    """_config_to_dict: 序列化配置对象。"""
    c = _config_obj()
    d = api._config_to_dict(c)
    assert d["id"] == "cfg-1"
    assert d["product_name"] == "霉酚酸"
    assert d["app_secret_configured"] is True
    assert d["app_secret_masked"] == "1234"
    assert d["sync_target"] == "production_plan"
    assert d["created_at"] == "2026-08-01T00:00:00"


@pytest.mark.anyio
async def test_list_feishu_configs() -> Any:
    """list_feishu_configs: 返回配置列表。"""
    session = AsyncMock()
    session.execute.return_value = _Result([_config_obj()])
    resp = await api.list_feishu_configs(session=session)
    data = json.loads(resp.body)["data"]
    assert len(data) == 1
    assert data[0]["product_name"] == "霉酚酸"


@pytest.mark.anyio
async def test_upsert_feishu_config_create() -> Any:
    """upsert_feishu_config: 创建新配置。"""
    session = AsyncMock(spec=AsyncSession)
    session.begin_nested = MagicMock(return_value=MagicMock())
    session.execute.return_value = _Result([])  # 无已有配置
    session.flush = AsyncMock()
    session.commit = AsyncMock()

    def _refresh(config: Any) -> Any:
        config.created_at = datetime(2026, 8, 1)
        config.updated_at = datetime(2026, 8, 2)

    session.refresh = AsyncMock(side_effect=_refresh)

    body = SimpleNamespace(
        source_url="", name="新配置", product_name="霉酚酸", app_id="cli_new",
        app_secret="secret", bitable_app_token="tok", table_id="tbx",
        sync_target="production_plan", is_active=True, remark="r",
    )
    with patch.object(
        api, "encrypt_secret", return_value="enc-secret"
    ), patch(
        "app.modules.production.auto_sync_service.discover_and_save_mapping",
        new=AsyncMock(return_value=None),
    ):
        resp = await api.upsert_feishu_config(
            body=cast(api.ProductionFeishuConfigUpsert, body), session=session
        )
    assert json.loads(resp.body)["message"] == "配置已保存"


@pytest.mark.anyio
async def test_upsert_feishu_config_update() -> Any:
    """upsert_feishu_config: 更新已有配置。"""
    session = AsyncMock(spec=AsyncSession)
    session.begin_nested = MagicMock(return_value=MagicMock())
    session.execute.return_value = _Result([_config_obj()])  # 已有配置
    session.flush = AsyncMock()
    session.refresh = AsyncMock()
    session.commit = AsyncMock()

    body = SimpleNamespace(
        source_url="", name="更新配置", product_name="霉酚酸", app_id="cli_new",
        app_secret="new_secret", bitable_app_token="tok2", table_id="tbx2",
        sync_target="production_plan", is_active=False, remark="r2",
    )
    with patch.object(
        api, "encrypt_secret", return_value="enc-secret"
    ), patch(
        "app.modules.production.auto_sync_service.discover_and_save_mapping",
        new=AsyncMock(return_value=None),
    ):
        resp = await api.upsert_feishu_config(
            body=cast(api.ProductionFeishuConfigUpsert, body), session=session
        )
    assert json.loads(resp.body)["message"] == "配置已保存"


async def test_sync_table_rolls_back_when_a_later_plan_page_fails(
    manual_guard: MagicMock,
) -> None:
    config = _config_obj()
    session = AsyncMock()
    session.get.return_value = config
    session.add = MagicMock()
    session.execute.return_value.scalar_one_or_none = lambda: None
    client = MagicMock()
    client.list_records = AsyncMock(side_effect=[
        {
            "items": [{"record_id": "first", "fields": {"日期": "2026-03-01"}}],
            "has_more": True, "page_token": "next",
        },
        RuntimeError("飞书第二页读取失败"),
    ])
    with (
        patch.object(plans, "ProductionFeishuClient", return_value=client),
        patch.object(plans, "decrypt_secret", return_value="demo-secret"),
    ):
        response = await api.sync_feishu_table(
            "10000000-0000-0000-0000-000000000000", session
        )

    assert response.status_code == 500
    manual_guard.assert_called_once_with("production:ledger:MC", sync_control.MANUAL)
    assert client.list_records.await_count == 2
    session.add.assert_called_once()
    session.flush.assert_awaited_once()
    session.rollback.assert_awaited_once()
    session.commit.assert_not_awaited()


async def test_schedule_config_and_sync_are_scoped_to_the_selected_products(
    manual_guard: MagicMock,
) -> None:
    config = _config_obj()
    config.id = uuid4()
    config.sync_target = "schedule_excel"
    other = _config_obj()
    other.sync_target = "schedule_excel"
    other.product_name = "美伐他汀"
    session = AsyncMock(spec=AsyncSession)
    session.execute.return_value = _Result([config, other])
    session.get.return_value = config
    app = FastAPI()
    app.include_router(api.router, prefix="/api/v1/production")

    async def get_session() -> Any:
        yield session

    app.dependency_overrides[get_db] = get_session
    changes = {"product_name": "霉酚酸", "sync_target": "schedule_excel"}
    sync = AsyncMock(
        side_effect=[
            {"archive_status": "unchanged", "row_count": 8},
            ScheduleFeishuSyncError("模拟读取失败"),
            api.ScheduleProductMismatchError("工作表标题显示为苯丙氨酸排产"),
        ]
    )
    path = f"/feishu/tables/{config.id}/sync"
    prefix = "/api/v1/production"
    page = current_page_key.set("production:plan:scheduling")
    sections = current_page_visible_sections.set(["MC"])
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            with patch.object(api, "sync_config_by_target", sync):
                response = await client.get(f"{prefix}/feishu-configs")
                assert response.status_code == 200
                assert [row["product_name"] for row in response.json()["data"]] == [
                    "霉酚酸",
                ]

                response = await client.put(f"{prefix}/feishu-configs", json=changes)
                assert response.status_code == 200
                assert response.json()["data"]["sync_target"] == "schedule_excel"
                session.begin_nested.assert_not_called()

                response = await client.put(
                    f"{prefix}/feishu-configs",
                    json={**changes, "product_name": "美伐他汀"},
                )
                assert response.status_code == 403

                response = await client.post(f"{prefix}{path}")
                assert response.status_code == 200
                assert response.json()["data"]["table"]["sync_status"] == "success"
                assert response.json()["message"] == "排产内容无变化，未重复存档"
                manual_guard.assert_called_once_with(
                    "production:schedule:MC", sync_control.MANUAL
                )

                response = await client.post(f"{prefix}{path}")
                assert response.status_code == 502
                assert "检查表格配置和权限" in response.json()["detail"]
                session.rollback.assert_awaited_once()

                response = await client.post(f"{prefix}{path}")
                assert response.status_code == 422
                assert "苯丙氨酸" in response.json()["detail"]
                assert session.rollback.await_count == 2

                for active, deleted in [(False, False), (True, True)]:
                    config.is_active, config.is_deleted = active, deleted
                    response = await client.post(f"{prefix}{path}")
                    assert response.status_code == 409
                    assert response.json()["detail"] == "该数据源已停用"

                session.get.return_value = other
                response = await client.post(f"{prefix}{path}")
                assert response.status_code == 403
                assert sync.await_count == 3
                assert manual_guard.call_count == 3
    finally:
        current_page_visible_sections.reset(sections)
        current_page_key.reset(page)


async def test_user_who_can_view_schedule_can_configure_test_and_sync(
    monkeypatch: pytest.MonkeyPatch,
    manual_guard: MagicMock,
) -> None:
    config = _config_obj()
    config.id = uuid4()
    config.sync_target = "schedule_excel"
    session = AsyncMock(spec=AsyncSession)
    session.execute.return_value = _Result([config])
    session.get.return_value = config
    actor = SimpleNamespace(id=uuid4(), role="user", status="active")
    page_key = "production:plan:scheduling"
    grant = EffectivePageGrantOut(
        page_key=page_key,
        module_code="production",
        permissions=["access", "query"],
        sensitive_actions=[],
        visible_sections=["MC"],
        data_scope=PageDataScopeInput(scope_type="all"),
        source="user",
    )
    monkeypatch.setattr(
        PagePermissionService, "effective_grants", AsyncMock(return_value=[grant])
    )
    sync = AsyncMock(return_value={})
    monkeypatch.setattr(api, "sync_config_by_target", sync)
    monkeypatch.setattr(api, "encrypt_secret", lambda _: "encrypted-fixture")
    feishu = MagicMock()
    feishu.check_credentials = AsyncMock()
    feishu.list_fields = AsyncMock(side_effect=ValueError("电子表格"))
    monkeypatch.setattr(api, "ProductionFeishuClient", MagicMock(return_value=feishu))
    read_sheet = AsyncMock(return_value=[["模拟排产表"]])
    monkeypatch.setattr(api, "read_text_sheet", read_sheet)

    app = FastAPI()
    app.include_router(
        api.router,
        prefix="/api/v1/production",
        dependencies=[Depends(deps.require_module_view("production"))],
    )
    app.dependency_overrides[get_db] = lambda: session
    app.dependency_overrides[deps.get_current_user] = lambda: actor
    path = "/api/v1/production/feishu/schedule"
    body = {
        "product_name": "霉酚酸",
        "sync_target": "schedule_excel",
        "app_id": "fixture-app",
        "app_secret": "fixture-secret",
        "bitable_app_token": "fixture-book",
        "table_id": "fixture-sheet",
    }
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test",
        headers={"X-Dazah-Page-Key": page_key},
    ) as client:
        saved = await client.post(f"{path}/config", json=body)
        assert saved.status_code == 200
        assert saved.json()["data"]["product_name"] == "霉酚酸"
        tested = await client.post(f"{path}/config/test", json=body)
        assert tested.status_code == 200
        assert tested.json()["data"]["ok"] is True
        synced = await client.post(f"{path}/{config.id}/sync")
        assert synced.status_code == 200
        assert synced.json()["data"]["table"]["sync_status"] == "success"

        outside = {**body, "product_name": "美伐他汀"}
        assert (await client.post(f"{path}/config", json=outside)).status_code == 403
        outside_test = await client.post(f"{path}/config/test", json=outside)
        assert outside_test.status_code == 403
        disable = await client.post(f"{path}/config", json={**body, "is_active": False})
        assert disable.status_code == 422
        config.product_name = "美伐他汀"
        assert (await client.post(f"{path}/{config.id}/sync")).status_code == 403
        config.sync_target = "production_plan"
        assert (await client.post(f"{path}/{config.id}/sync")).status_code == 404
        assert (await client.put(
            "/api/v1/production/feishu-configs", json=body
        )).status_code == 403

        grant.permissions = ["access"]
        assert (await client.post(f"{path}/config", json=body)).status_code == 403
        assert (await client.post(f"{path}/config/test", json=body)).status_code == 403
        assert (await client.post(f"{path}/{config.id}/sync")).status_code == 403
    sync.assert_awaited_once()
    manual_guard.assert_called_once_with("production:schedule:MC", sync_control.MANUAL)
    assert read_sheet.await_count == 2  # 保存与测试连接都核对表头
    assert all(
        call.kwargs["cell_range"] == "A1:D10" for call in read_sheet.await_args_list
    )


@pytest.mark.anyio
async def test_saved_schedule_without_link_requires_the_same_app(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _config_obj()
    config.sync_target = "schedule_excel"
    session = AsyncMock(spec=AsyncSession)
    session.scalar.return_value = config
    session.execute.return_value = _Result([config])
    read = AsyncMock(return_value=[["2026年09月MC放罐计划"]])
    monkeypatch.setattr(api, "read_text_sheet", read)
    monkeypatch.setattr(api, "decrypt_secret", lambda _: "fixture")
    body = api.ProductionFeishuConfigUpsert(
        product_name=config.product_name,
        sync_target=config.sync_target,
        app_id=config.app_id,
        bitable_app_token=config.bitable_app_token,
        table_id=config.table_id,
    )
    await api.test_schedule_feishu_config(body, session)
    await api.upsert_schedule_feishu_config(body, session)
    assert read.await_count == 2
    assert config.encrypted_app_secret == "enc"
    body.app_id = "other"
    with pytest.raises(HTTPException, match="首次配置或更换应用"):
        await api.upsert_schedule_feishu_config(body, session)
    session.scalar.return_value = None
    with pytest.raises(HTTPException, match="首次配置或更换应用"):
        await api.test_schedule_feishu_config(body, session)
    assert read.await_count == 2


@pytest.mark.anyio
async def test_schedule_invalid_or_unreadable_header_never_saves(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = AsyncMock(spec=AsyncSession)
    session.execute.return_value = _Result([])
    read = AsyncMock(side_effect=RuntimeError("provider detail"))
    monkeypatch.setattr(api, "read_text_sheet", read)
    body = api.ProductionFeishuConfigUpsert(
        product_name="LV", sync_target="schedule_excel",
        app_id="fixture", app_secret="fixture", bitable_app_token="book",
        table_id="../other",
    )
    with pytest.raises(HTTPException, match="工作表 ID"):
        await api.upsert_schedule_feishu_config(body, session)
    read.assert_not_awaited()
    body.table_id = "tab"
    with pytest.raises(HTTPException, match="无法读取排产表头") as error:
        await api.upsert_schedule_feishu_config(body, session)
    assert error.value.status_code == 502
    assert "provider detail" not in error.value.detail
    session.add.assert_not_called()
