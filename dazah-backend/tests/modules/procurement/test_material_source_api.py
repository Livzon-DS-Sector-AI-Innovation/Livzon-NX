import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as _SimpleNamespace
from typing import Any
from unittest.mock import ANY, AsyncMock
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.database import get_db
from app.main import app
from app.modules.procurement import api as procurement_api
from app.modules.procurement.material_source import (
    MATERIAL_SYNC_LEASE,
    MaterialSourcePermissionError,
    MaterialSourceTimeoutError,
)
from app.modules.procurement.models import MaterialCatalogRecord, MaterialSourceConfig
from app.modules.procurement.repository import MaterialSourceConfigRepository
from app.platform.identity.deps import get_current_user
from app.platform.identity.models import User, UserModuleGrant, UserPageGrant
from app.platform.identity.rbac import seed_menus

SimpleNamespace: Any = _SimpleNamespace


def _config() -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(),
        source_url="https://feishu.cn/base/appToken123456?table=tbl123456&view=vew123456",
        app_token="appToken123456",
        table_id="tbl123456",
        view_id="vew123456",
        material_code_field="物料编码",
        material_description_field="物料说明",
        rule_model_field="规格型号",
        last_test_status="success",
        last_test_error=None,
        last_tested_at=datetime(2026, 8, 14, tzinfo=UTC),
        sync_status="success",
        sync_error=None,
        last_synced_at=datetime(2026, 8, 14, tzinfo=UTC),
        last_sync_record_count=2,
        sync_total_records=None,
        sync_fetched_count=0,
        updated_at=datetime(2026, 8, 14, tzinfo=UTC),
    )


@pytest.fixture(autouse=True)
def simulate_warehouse_credentials_ready(monkeypatch):
    # Existing API workflow tests assume the warehouse Feishu app is configured.
    # The unconfigured-boundary test below restores the real guard explicitly.
    monkeypatch.setattr(
        procurement_api,
        "ensure_material_source_ready",
        AsyncMock(return_value=None),
    )


@pytest.fixture
async def admin_client(client: AsyncClient) -> Any:
    async def _override_current_user() -> Any:
        return SimpleNamespace(role="admin", status="active", id=uuid4())

    app.dependency_overrides[get_current_user] = _override_current_user
    try:
        yield client
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.fixture
async def regular_client(client: AsyncClient) -> Any:
    async def _override_current_user() -> Any:
        return SimpleNamespace(role="user", status="active", id=uuid4())

    app.dependency_overrides[get_current_user] = _override_current_user
    try:
        yield client
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.anyio
async def test_admin_can_get_and_save_material_source_config(
    admin_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _config()
    monkeypatch.setattr(
        procurement_api,
        "get_material_source_config",
        lambda _db: _async_value(config),
    )

    response = await admin_client.get("/api/v1/procurement/material-source-config")

    assert response.status_code == 200
    assert response.json()["data"]["table_id"] == "tbl123456"

    async def save(_db: Any, payload: Any, *, user_id: Any) -> Any:
        assert payload.source_url.startswith("https://feishu.cn/base/")
        assert user_id
        return config

    monkeypatch.setattr(procurement_api, "save_material_source_config", save)
    audit = _async_mock()
    monkeypatch.setattr(procurement_api, "record_audit_log", audit)
    response = await admin_client.put(
        "/api/v1/procurement/material-source-config",
        json={"source_url": config.source_url},
    )

    assert response.status_code == 200
    assert response.json()["data"]["rule_model_field"] == "规格型号"
    audit.assert_awaited_once()


@pytest.mark.anyio
async def test_non_admin_cannot_save_material_source_config(
    regular_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    save = _async_mock()
    monkeypatch.setattr(procurement_api, "save_material_source_config", save)

    response = await regular_client.put(
        "/api/v1/procurement/material-source-config",
        json={"source_url": "https://feishu.cn/base/appToken123456?table=tbl123456"},
    )

    assert response.status_code == 403
    save.assert_not_awaited()


@pytest.mark.anyio
async def test_admin_config_endpoints_map_material_source_errors(
    admin_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def test_config(*_args: Any, **_kwargs: Any) -> Any:
        raise MaterialSourcePermissionError("飞书多维表格访问失败")

    monkeypatch.setattr(
        procurement_api,
        "test_material_source_config",
        test_config,
    )
    response = await admin_client.post(
        "/api/v1/procurement/material-source-config/test",
        json={"source_url": _config().source_url},
    )

    assert response.status_code == 502
    assert response.json()["message"] == "飞书多维表格访问失败"

    async def save_config(*_args: Any, **_kwargs: Any) -> Any:
        raise MaterialSourceTimeoutError("飞书多维表格请求超时")

    monkeypatch.setattr(
        procurement_api,
        "save_material_source_config",
        save_config,
    )
    response = await admin_client.put(
        "/api/v1/procurement/material-source-config",
        json={"source_url": _config().source_url},
    )

    assert response.status_code == 504
    assert response.json()["message"] == "飞书多维表格请求超时"


class _FakeSyncSession:
    def __init__(self: Any) -> None:
        self.commit = AsyncMock()
        self.rollback = AsyncMock()
        self.refresh = AsyncMock()

    async def __aenter__(self: Any) -> "_FakeSyncSession":
        return self  # type: ignore[no-any-return]

    async def __aexit__(self: Any, *_args: Any) -> bool:
        return False


def _install_fake_sync_session(monkeypatch: pytest.MonkeyPatch) -> _FakeSyncSession:
    fake = _FakeSyncSession()
    monkeypatch.setattr(procurement_api, "async_session_factory", lambda: fake)
    return fake


@pytest.mark.anyio
async def test_admin_can_sync_material_source_and_records_audit(
    admin_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _config()
    run_id = uuid4()
    config.sync_status = "syncing"
    config.sync_run_id = run_id
    config.sync_heartbeat_at = datetime.now(UTC)
    claimed = AsyncMock(return_value=(config, run_id))
    sync = AsyncMock(return_value=SimpleNamespace(
        config=_config(), synced_count=24, deactivated_count=3,
    ))
    monkeypatch.setattr(procurement_api, "claim_material_source_sync", claimed)
    monkeypatch.setattr(procurement_api, "sync_material_source", sync)
    audit = AsyncMock()
    monkeypatch.setattr(procurement_api, "record_audit_log", audit)
    fake_session = _install_fake_sync_session(monkeypatch)

    response = await admin_client.post(
        "/api/v1/procurement/material-source-config/sync"
    )

    assert response.status_code == 200
    assert response.json()["message"] == "采购物料数据同步已启动"
    assert response.json()["data"]["config"]["sync_status"] == "syncing"
    assert "sync_run_id" not in response.json()["data"]["config"]
    assert response.json()["data"]["synced_count"] == 0
    assert response.json()["data"]["deactivated_count"] == 0
    sync.assert_awaited_once_with(fake_session, run_id=run_id, user_id=ANY)
    audit.assert_awaited_once_with(
        fake_session,
        action="procurement_material_source_synced",
        user_id=ANY,
        resource_type="procurement_material_source_config",
        resource_id=config.id,
        new_value={
            "synced_count": 24,
            "deactivated_count": 3,
            "sync_status": "success",
        },
    )
    fake_session.commit.assert_awaited_once()


@pytest.mark.anyio
async def test_authorized_user_can_list_material_catalog_with_filters(
    admin_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def list_catalog(_db: Any, **kwargs: Any) -> Any:
        assert kwargs == {
            "keyword": "MAT",
            "material_code": "MAT-001",
            "material_description": "第一条",
            "rule_model": "A",
            "page": 2,
            "page_size": 20,
        }
        record: Any = SimpleNamespace(
            id=uuid4(),
            feishu_record_id="rec-1",
            material_code="MAT-001",
            material_description="第一条",
            rule_model="A",
            feishu_created_time=None,
            feishu_last_modified_time=None,
            last_synced_at=datetime(2026, 8, 14, tzinfo=UTC),
        )
        return [record], 1, _config()

    monkeypatch.setattr(procurement_api, "list_material_catalog", list_catalog)
    response = await admin_client.get(
        "/api/v1/procurement/material-catalog"
        "?keyword=MAT&material_code=MAT-001&material_description=%E7%AC%AC%E4%B8%80%E6%9D%A1"
        "&rule_model=A&page=2&page_size=20"
    )

    assert response.status_code == 200
    assert response.json()["data"][0]["material_code"] == "MAT-001"
    assert response.json()["meta"] == {
        "page": 2,
        "page_size": 20,
        "total": 1,
        "sync_status": "success",
        "sync_error": None,
        "last_synced_at": "2026-08-14T00:00:00Z",
        "last_sync_record_count": 2,
        "sync_total_records": None,
        "sync_fetched_count": 0,
        "sync_phase": "idle",
        "sync_persisted_count": 0,
        "sync_heartbeat_at": None,
        "last_successful_modified_time": None,
    }


@pytest.mark.anyio
@pytest.mark.parametrize("symbol", ["%", "_", "\\", "%_"])
async def test_catalog_and_options_search_material_symbols_literally(
    admin_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    symbol: str,
) -> None:
    config = MaterialSourceConfig(
        config_key=f"literal-material-test-{uuid4()}",
        source_url="https://feishu.cn/base/appFixture?table=tblFixture",
        app_token="appFixture",
        table_id="tblFixture",
        material_code_field="物料编码",
        material_description_field="物料说明",
        rule_model_field="规格型号",
        last_synced_at=datetime.now(UTC),
    )
    db_session.add(config)
    await db_session.flush()
    monkeypatch.setattr(MaterialSourceConfigRepository, "CONFIG_KEY", config.config_key)
    term = f"mat{symbol}"
    records = [
        ("similar", "MAT-001", "说明A", "规格A"),
        ("exact", term.upper(), f"说明{symbol}", f"规格{symbol}"),
        ("prefix", f"{term.upper()}X", "其他说明", "其他规格"),
        ("contains", f"A{term.upper()}", "其他说明", "其他规格"),
    ]
    db_session.add_all([
        MaterialCatalogRecord(
            source_config_id=config.id,
            feishu_record_id=record_id,
            material_code=code,
            material_description=description,
            rule_model=rule,
        )
        for record_id, code, description, rule in records
    ])
    await db_session.flush()

    async def override_db() -> AsyncIterator[AsyncSession]:
        yield db_session

    monkeypatch.setitem(app.dependency_overrides, get_db, override_db)
    base = "/api/v1/procurement"
    for field, value, expected in (
        ("keyword", term, {"exact", "prefix", "contains"}),
        ("material_code", term, {"exact", "prefix", "contains"}),
        ("material_description", f"说明{symbol}", {"exact"}),
        ("rule_model", f"规格{symbol}", {"exact"}),
    ):
        catalog = await admin_client.get(
            f"{base}/material-catalog", params={field: value}
        )
        assert catalog.status_code == 200, catalog.text
        assert catalog.json()["meta"]["total"] == len(expected)
        assert {row["feishu_record_id"] for row in catalog.json()["data"]} == expected

    options = await admin_client.get(
        f"{base}/material-options", params={"keyword": term, "limit": 3}
    )
    assert options.status_code == 200, options.text
    assert [row["record_id"] for row in options.json()["data"]] == [
        "exact", "prefix", "contains",
    ]


@pytest.mark.anyio
async def test_regular_user_can_query_duplicate_material_options(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Seed the live page catalog before creating rows in the rollback-scoped
    # session; ``seed_menus`` commits by design.
    await seed_menus(db_session)

    async def override_db() -> Any:
        yield db_session

    original_db_override = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = override_db
    user = User(
        name="采购物料联想测试用户",
        username=f"material-options-{uuid4().hex[:12]}",
        role="user",
        status="active",
        auth_source="local",
    )
    db_session.add(user)
    await db_session.flush()

    async def override_current_user() -> User:
        return user

    app.dependency_overrides[get_current_user] = override_current_user
    db_session.add(
        UserModuleGrant(
            user_id=user.id,
            module_code="procurement",
            permissions=["module.view"],
            data_scope={},
            grant_version=1,
            granted_by=user.id,
            status="active",
        )
    )
    db_session.add(
        UserPageGrant(
            user_id=user.id,
            page_key="purchasing:request:request-hardware",
            permissions=["access", "query"],
            sensitive_actions=[],
            scope_type="department_tree",
            department_ids=[],
        )
    )
    await db_session.flush()

    async def list_options(_db: Any, *, keyword: Any, limit: Any) -> Any:
        assert keyword == "MAT"
        assert limit == 20
        return [
            {
                "record_id": "rec-1",
                "material_code": "MAT-001",
                "material_description": "第一条",
                "rule_model": "A",
            },
            {
                "record_id": "rec-2",
                "material_code": "MAT-001",
                "material_description": "第二条",
                "rule_model": "B",
            },
        ]

    monkeypatch.setattr(procurement_api, "list_material_options", list_options)
    try:
        response = await client.get(
            "/api/v1/procurement/material-options?keyword=MAT",
            headers={"X-Dazah-Page-Key": "purchasing:request:request-hardware"},
        )

        assert response.status_code == 200
        assert [item["record_id"] for item in response.json()["data"]] == [
            "rec-1",
            "rec-2",
        ]
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        if original_db_override is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = original_db_override


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("error", "status_code"),
    [
        (MaterialSourcePermissionError("飞书多维表格访问失败"), 502),
        (MaterialSourceTimeoutError("飞书多维表格请求超时"), 504),
    ],
)
async def test_material_option_external_failures_have_stable_status(
    admin_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    status_code: int,
) -> None:
    async def list_options(*_args: Any, **_kwargs: Any) -> Any:
        raise error

    monkeypatch.setattr(procurement_api, "list_material_options", list_options)
    response = await admin_client.get(
        "/api/v1/procurement/material-options?keyword=MAT",
        headers={"X-Dazah-Page-Key": "purchasing:request:request-hardware"},
    )

    assert response.status_code == status_code, response.text
    assert response.json()["message"] in {
        "飞书多维表格访问失败",
        "飞书多维表格请求超时",
    }


@pytest.mark.anyio
async def test_material_options_timeout_returns_504(
    admin_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def list_options(*_args: Any, **_kwargs: Any) -> Any:
        raise MaterialSourceTimeoutError("飞书物料数据源请求超时")

    monkeypatch.setattr(procurement_api, "list_material_options", list_options)
    response = await admin_client.get(
        "/api/v1/procurement/material-options?keyword=MAT",
        headers={"X-Dazah-Page-Key": "purchasing:request:request-hardware"},
    )

    assert response.status_code == 504, response.text
    assert response.json()["message"] == "飞书物料数据源请求超时"


class _AsyncMock:
    def __init__(self: Any) -> None:
        self.await_count = 0

    def assert_awaited_once(self: Any) -> None:
        assert self.await_count == 1

    def assert_not_awaited(self: Any) -> None:
        assert self.await_count == 0

    async def __call__(self: Any, *_args: Any, **_kwargs: Any) -> Any:
        self.await_count += 1


def _async_mock() -> _AsyncMock:
    return _AsyncMock()


async def _async_value(value: Any) -> Any:
    return value


async def test_sync_route_serializes_claim_and_recovers_expired_run(
    admin_client: AsyncClient,
    mirror_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_key = f"lease-test-{uuid4()}"
    monkeypatch.setattr(MaterialSourceConfigRepository, "CONFIG_KEY", config_key)
    dispatched = AsyncMock()
    monkeypatch.setattr(procurement_api, "_run_material_source_sync", dispatched)
    config = MaterialSourceConfig(
        config_key=config_key,
        source_url="https://feishu.cn/base/appToken123456?table=tbl123456",
        app_token="appToken123456",
        table_id="tbl123456",
        material_code_field="物料编码",
        material_description_field="物料说明",
        rule_model_field="规格型号",
    )
    async with mirror_session_factory() as session:
        session.add(config)
        await session.commit()

    route = "/api/v1/procurement/material-source-config"
    previous_db = app.dependency_overrides[get_db]

    async def request_session():
        async with mirror_session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = request_session
    try:
        attempts = await asyncio.gather(
            admin_client.post(f"{route}/sync"), admin_client.post(f"{route}/sync")
        )
        assert sorted(response.status_code for response in attempts) == [200, 409]
        started = next(response for response in attempts if response.status_code == 200)
        assert started.status_code == 200, started.text
        assert started.json()["data"]["config"]["sync_status"] == "syncing"
        assert started.json()["data"]["config"]["updated_at"]
        first_run = dispatched.await_args.kwargs["run_id"]
        dispatched.assert_awaited_once()

        async with mirror_session_factory() as session:
            active = await session.get(MaterialSourceConfig, config.id)
            assert active is not None and active.sync_run_id == first_run
            active.sync_heartbeat_at = datetime.now(UTC) - (
                MATERIAL_SYNC_LEASE + timedelta(seconds=1)
            )
            await session.commit()

        expired = await admin_client.get(route)
        assert expired.status_code == 200
        assert expired.json()["data"]["sync_status"] == "error"
        restarted = await admin_client.post(f"{route}/sync")
        assert restarted.status_code == 200
        assert restarted.json()["data"]["config"]["sync_status"] == "syncing"
        assert dispatched.await_args.kwargs["run_id"] != first_run
        assert dispatched.await_count == 2
    finally:
        app.dependency_overrides[get_db] = previous_db
        async with mirror_session_factory() as session:
            await session.execute(delete(MaterialSourceConfig).where(
                MaterialSourceConfig.id == config.id
            ))
            await session.commit()


@pytest.mark.anyio
async def test_unconfigured_warehouse_credentials_return_503_before_config_read(
    admin_client, monkeypatch
):
    from app.modules.procurement import material_source

    monkeypatch.setattr(
        procurement_api,
        "ensure_material_source_ready",
        material_source.ensure_material_source_ready,
    )

    async def _no_warehouse_credentials(db: Any) -> Any:
        return None

    monkeypatch.setattr(
        "app.modules.warehouse.public_api.get_active_feishu_credentials",
        _no_warehouse_credentials,
    )
    read = AsyncMock()
    monkeypatch.setattr(procurement_api, "get_material_source_config", read)
    response = await admin_client.post(
        "/api/v1/procurement/material-source-config/sync"
    )
    assert response.status_code == 503
    assert "仓储设置中配置飞书应用" in response.text
    read.assert_not_awaited()
    response = await admin_client.post(
        "/api/v1/procurement/material-source-config/test",
        json={"source_url": _config().source_url},
    )
    assert response.status_code == 503
    assert "仓储设置中配置飞书应用" in response.text
