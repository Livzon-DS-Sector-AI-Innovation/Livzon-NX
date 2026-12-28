"""发酵车间看板端点集成测试。

- HTTP 层：真实路由；服务层 DB 调用 mock（conftest 共享回滚会话不承载
  真实查询，任何事务都会在其 teardown 触发跨事件循环错误）。
- 真库冒烟：测试体内自建会话走检修 CRUD 与看板加载。

认证：override get_current_user 提供内存管理员。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

import app.modules.production.fermentation_board_api as board_api
import app.platform.identity.rbac as identity_rbac
from app.core.database import get_db
from app.main import app
from app.modules.production import fermentation_board_service as board
from app.modules.production import schedule_anomaly_service, schedule_todo_service
from app.platform.identity.deps import get_current_user
from app.platform.identity.models import User
from tests.unit.test_fermentation_board_service import _mini_rows

API = "/api/v1/production"


def _fake_maintenance(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "tank_no": "302A",
        "reason": "滤芯更换",
        "started_at": "2026-09-08T08:00:00",
    }
    payload.update(overrides)
    return payload


@pytest.fixture
def mock_db_service(monkeypatch: Any) -> None:
    """HTTP 层不触碰数据库。"""
    monkeypatch.setattr(
        board,
        "load_archive_covering",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(board, "load_latest_archive", AsyncMock(return_value=None))
    monkeypatch.setattr(board, "list_active_maintenance", AsyncMock(return_value=[]))
    monkeypatch.setattr(board, "upsert_maintenance", AsyncMock())
    monkeypatch.setattr(board, "delete_maintenance", AsyncMock())
    monkeypatch.setattr(board, "get_maintenance", AsyncMock(return_value=None))
    monkeypatch.setattr(board, "list_batch_actuals", AsyncMock(return_value=[]))
    monkeypatch.setattr(board, "get_batch_actual", AsyncMock(return_value=None))
    monkeypatch.setattr(board, "get_month_setting", AsyncMock(return_value=None))
    monkeypatch.setattr(board, "upsert_month_setting", AsyncMock())
    monkeypatch.setattr(
        board, "sum_extraction_daily_reports", AsyncMock(return_value=[])
    )
    monkeypatch.setattr(
        board,
        "get_warehouse_finished_inbound_kg",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(
        schedule_anomaly_service,
        "list_anomalies_for_export",
        AsyncMock(return_value=[]),
    )
    # 看板播报里的待处理提示（换表变动 / 漏录进罐）：默认没有待处理事项
    monkeypatch.setattr(
        schedule_todo_service, "list_open_changes", AsyncMock(return_value=[])
    )
    monkeypatch.setattr(
        schedule_todo_service,
        "list_missing_inoculations",
        AsyncMock(return_value=[]),
    )


@pytest.fixture
async def auth_client(
    client: AsyncClient, monkeypatch: Any
) -> AsyncIterator[AsyncClient]:
    # 默认按管理员（通配权限）解析工段数据权限，工段矩阵用 stage_perms 覆盖
    monkeypatch.setattr(
        identity_rbac,
        "resolve_user_permissions",
        AsyncMock(return_value=["*"]),
    )

    async def _override_current_user() -> User:
        return User(
            id=uuid.uuid4(),
            name="看板测试用户",
            username=f"board-test-{uuid.uuid4().hex[:10]}",
            role="admin",
            status="active",
            auth_source="local",
            grant_version=0,
        )

    app.dependency_overrides[get_current_user] = _override_current_user
    try:
        yield client
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.fixture
def stage_perms(monkeypatch: Any):
    """设定当前用户的工段数据权限码（覆盖默认通配）。"""

    def _set(perms: list[str]) -> None:
        monkeypatch.setattr(
            identity_rbac,
            "resolve_user_permissions",
            AsyncMock(return_value=perms),
        )

    return _set


@pytest.mark.anyio
async def test_board_returns_unified_period_fallback_when_no_archive(
    auth_client: AsyncClient,
    mock_db_service: None,
) -> None:
    """新产品排产未上传：返回统一扎帐周期兜底结构而非空数据。"""
    response = await auth_client.get(f"{API}/fermentation-board")
    assert response.status_code == 200
    body = response.json()
    assert body["code"] == 200
    data = body["data"]
    assert data["covered"] is False
    assert data["kpis"] is None
    assert data["tanks"] == []
    assert data["recent"] == []
    # 统一扎帐周期（27日～26日）覆盖今天 → 周期结构与当前周期标记返回
    assert data["period"] is not None
    assert data["is_current_period"] is True
    assert data["alerts"] == []


@pytest.mark.anyio
async def test_board_builds_payload_from_latest_archive(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
) -> None:
    fake_payload = {
        "now": "2026-09-08T12:00:00",
        "period": {
            "start": "2026-08-27",
            "end": "2026-09-26",
            "label": "8月27日～9月26日",
        },
        "kpis": {
            "month_planned": 31,
            "month_done_planned": 10,
            "running": 2,
            "pending": 5,
        },
        "tanks": [
            {
                "tank_no": "302A",
                "status": "running",
                "batch_no": "FA26234",
                "inoculate_at": "2026-09-06T21:00:00",
                "cultured_hours": 39.0,
                "cycle_hours": 72,
                "dump_at": "2026-09-09T10:00:00",
                "note": "距放罐约 46h",
            }
        ],
        "recent": [],
        "trend": None,
        "alerts": [{"level": "info", "text": "车间运行正常，无待处理预警"}],
    }
    _patch_period(monkeypatch, date(2026, 8, 27), date(2026, 9, 26))
    monkeypatch.setattr(board, "build_board", MagicMock(return_value=fake_payload))

    response = await auth_client.get(f"{API}/fermentation-board")
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["kpis"]["month_planned"] == 31
    assert data["tanks"][0]["tank_no"] == "302A"
    assert "is_current_period" in data
    # 存档没有可解析的安排：批次时间线未接入，前端退回按罐展示
    assert data["batch_timeline"] is False
    assert data["batches"] == []


@pytest.mark.anyio
async def test_board_historical_period_view(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
) -> None:
    """历史周期：按真实当前时间回看（不回到周期末）、不读取检修、产量按周期过滤。"""
    # 选一个必然早于今天的周期（今天 >= 2026-09 时 2026-05 周期必为历史）
    _patch_period(monkeypatch, date(2026, 4, 27), date(2026, 5, 26))
    build_mock = MagicMock(return_value={"kpis": {}, "period": {}})
    monkeypatch.setattr(board, "build_board", build_mock)

    response = await auth_client.get(f"{API}/fermentation-board?date=2026-05-10")
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["is_current_period"] is False
    as_of = build_mock.call_args.args[2]
    # as_of 为真实当前时间（而非周期末 2026-05-26）
    assert as_of > datetime(2026, 9, 1)
    # 历史视图不加载当前检修标注
    board.list_active_maintenance.assert_not_called()
    # 产量列表按周期边界查询
    kwargs = board.list_batch_actuals.call_args.kwargs
    assert kwargs["period_start"] == date(2026, 4, 27)
    assert kwargs["period_end"] == date(2026, 5, 26)


def _patch_period(monkeypatch: Any, start: date, end: date) -> None:
    """让看板端点按指定周期解析（mock 存档与周期定位）。"""
    monkeypatch.setattr(
        board,
        "load_archive_covering",
        AsyncMock(return_value=SimpleNamespace(rows=[])),
    )
    monkeypatch.setattr(
        board,
        "find_period_block",
        MagicMock(
            return_value={
                "start_row": 0,
                "start": start,
                "end": end,
                "label": f"{start.month}月{start.day}日～{end.month}月{end.day}日",
            }
        ),
    )


@pytest.mark.anyio
async def test_board_passes_actuals_to_build_board(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
) -> None:
    _patch_period(monkeypatch, date(2026, 8, 27), date(2026, 9, 26))
    monkeypatch.setattr(
        board,
        "list_batch_actuals",
        AsyncMock(
            return_value=[
                SimpleNamespace(
                    id="1",
                    batch_no="FA26232",
                    dump_date=None,
                    inoculated_at=None,
                    dumped_at=None,
                    yield_kg=88.5,
                    extract_kg=None,
                    remark=None,
                )
            ]
        ),
    )
    build_mock = MagicMock(return_value={"kpis": {}})
    monkeypatch.setattr(board, "build_board", build_mock)

    response = await auth_client.get(f"{API}/fermentation-board")
    assert response.status_code == 200
    assert build_mock.call_args.kwargs["actuals"][0]["batch_no"] == "FA26232"


@pytest.mark.anyio
async def test_month_capacity_set_and_board_carries(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
) -> None:
    # 设置端点：周期来自最新存档
    monkeypatch.setattr(
        board,
        "load_latest_archive",
        AsyncMock(return_value=SimpleNamespace(rows=[])),
    )
    monkeypatch.setattr(board, "current_period", MagicMock(return_value=None))
    rejected = await auth_client.post(
        f"{API}/fermentation-month-capacity",
        json={"planned_capacity_kg": 930000},
    )
    assert rejected.status_code == 400

    from datetime import date

    monkeypatch.setattr(
        board,
        "current_period",
        MagicMock(return_value=(date(2026, 8, 27), date(2026, 9, 26))),
    )
    setting = SimpleNamespace(
        id="s1",
        period_start=date(2026, 8, 27),
        period_end=date(2026, 9, 26),
        planned_capacity_kg=930000.0,
    )
    monkeypatch.setattr(board, "upsert_month_setting", AsyncMock(return_value=setting))
    saved = await auth_client.post(
        f"{API}/fermentation-month-capacity",
        json={"planned_capacity_kg": 930000},
    )
    assert saved.status_code == 200
    assert saved.json()["data"]["planned_capacity_kg"] == 930000.0
    kwargs = board.upsert_month_setting.call_args.kwargs
    assert kwargs["period_start"] == date(2026, 8, 27)
    assert kwargs["planned_capacity_kg"] == 930000

    # 看板带出产能
    _patch_period(monkeypatch, date(2026, 8, 27), date(2026, 9, 26))
    monkeypatch.setattr(
        board,
        "build_board",
        MagicMock(
            return_value={
                "kpis": {},
                "period": {"start": "2026-08-27", "end": "2026-09-26", "label": ""},
            }
        ),
    )
    monkeypatch.setattr(board, "get_month_setting", AsyncMock(return_value=setting))
    res = await auth_client.get(f"{API}/fermentation-board")
    assert res.status_code == 200
    assert res.json()["data"]["month_planned_capacity_kg"] == 930000.0


@pytest.mark.anyio
async def test_batch_actuals_list_filtered_by_period(
    auth_client: AsyncClient,
    mock_db_service: None,
) -> None:
    listed = await auth_client.get(
        f"{API}/fermentation-batch-actuals"
        "?period_start=2026-08-27&period_end=2026-09-26"
    )
    assert listed.status_code == 200
    kwargs = board.list_batch_actuals.call_args.kwargs
    assert kwargs["period_start"] == date(2026, 8, 27)
    assert kwargs["period_end"] == date(2026, 9, 26)


@pytest.mark.anyio
async def test_batch_actuals_crud_endpoints(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
) -> None:
    item = SimpleNamespace(
        id="x",
        batch_no="FA26232",
        product_code="FA",
        dump_date=date(2026, 9, 9),
        inoculated_at=datetime(2026, 9, 8, 21, 30),
        dumped_at=None,
        yield_kg=100.0,
        extract_kg=None,
        remark="染菌批",
    )
    monkeypatch.setattr(board, "list_batch_actuals", AsyncMock(return_value=[item]))
    monkeypatch.setattr(board, "upsert_batch_actual", AsyncMock(return_value=item))

    listed = await auth_client.get(f"{API}/fermentation-batch-actuals")
    assert listed.status_code == 200
    assert listed.json()["data"][0]["batch_no"] == "FA26232"
    assert "tank_no" in listed.json()["data"][0]

    saved = await auth_client.post(
        f"{API}/fermentation-batch-actuals",
        json={
            "batch_no": "FA26232",
            "dump_date": "2026-09-09",
            "yield_kg": 100.0,
            "remark": "染菌批",
        },
    )
    assert saved.status_code == 200
    assert saved.json()["data"]["yield_kg"] == 100.0
    assert saved.json()["data"]["remark"] == "染菌批"
    assert board.upsert_batch_actual.call_args.kwargs["batch_no"] == "FA26232"
    assert board.upsert_batch_actual.call_args.kwargs["remark"] == "染菌批"

    monkeypatch.setattr(board, "get_batch_actual", AsyncMock(return_value=item))
    monkeypatch.setattr(board, "delete_batch_actual", AsyncMock())
    delete_id = uuid.uuid4()
    deleted = await auth_client.delete(f"{API}/fermentation-batch-actuals/{delete_id}")
    assert deleted.status_code == 200

    monkeypatch.setattr(board, "get_batch_actual", AsyncMock(return_value=None))
    missing_id = uuid.uuid4()
    missing = await auth_client.delete(f"{API}/fermentation-batch-actuals/{missing_id}")
    assert missing.status_code == 404


@pytest.mark.anyio
async def test_batch_actuals_rejects_statin_turn_pair_single_batch(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
) -> None:
    """他汀倒罐对防呆：单批号录入被 400 拒绝并给出复合批号；
    复合批号与直放批正常放行；无存档时不拦截。"""
    from tests.unit.test_fermentation_board_service import _statin_rows

    item = SimpleNamespace(
        id="x",
        batch_no="MV-26069/070",
        product_code="MV",
        dump_date=date(2026, 6, 13),
        inoculated_at=None,
        dumped_at=None,
        yield_kg=2400.0,
        extract_kg=None,
        remark=None,
    )
    monkeypatch.setattr(
        board,
        "load_latest_archive",
        AsyncMock(return_value=SimpleNamespace(rows=_statin_rows())),
    )
    monkeypatch.setattr(board, "upsert_batch_actual", AsyncMock(return_value=item))

    # 倒罐对成员单批号 → 400，文案带复合批号，且未触达写入
    rejected = await auth_client.post(
        f"{API}/fermentation-batch-actuals?product=MV",
        json={"batch_no": "MV-26069", "dump_date": "2026-06-13", "yield_kg": 2400.0},
    )
    assert rejected.status_code == 400
    assert "MV-26069/070" in rejected.json()["message"]
    board.upsert_batch_actual.assert_not_awaited()

    # 复合批号 → 放行
    saved = await auth_client.post(
        f"{API}/fermentation-batch-actuals?product=MV",
        json={
            "batch_no": "MV-26069/070",
            "dump_date": "2026-06-13",
            "yield_kg": 2400.0,
        },
    )
    assert saved.status_code == 200
    assert saved.json()["data"]["yield_kg"] == 2400.0

    # 直放批单批号 → 放行
    direct = await auth_client.post(
        f"{API}/fermentation-batch-actuals?product=MV",
        json={"batch_no": "MV-26063", "dump_date": "2026-06-04", "yield_kg": 800.0},
    )
    assert direct.status_code == 200

    # 无存档（排产未上传）→ 不拦截
    monkeypatch.setattr(board, "load_latest_archive", AsyncMock(return_value=None))
    no_archive = await auth_client.post(
        f"{API}/fermentation-batch-actuals?product=MV",
        json={"batch_no": "MV-26069", "dump_date": "2026-06-13", "yield_kg": 2400.0},
    )
    assert no_archive.status_code == 200


@pytest.mark.anyio
async def test_maintenance_mark_list_release_via_mock(
    auth_client: AsyncClient,
    mock_db_service: None,
) -> None:
    client = auth_client
    item_id = str(uuid.uuid4())

    async def _fake_upsert(*_args: Any, **_kwargs: Any) -> Any:
        return SimpleNamespace(
            id=item_id,
            tank_no="302A",
            reason="滤芯更换",
            started_at=datetime(2026, 9, 8, 8, 0, 0),
            expected_recovery_date=None,
        )

    board.upsert_maintenance.side_effect = _fake_upsert
    marked = await client.post(
        f"{API}/tank-maintenance",
        json={"tank_no": "302A", "reason": "滤芯更换"},
    )
    assert marked.status_code == 200
    assert marked.json()["data"]["id"] == item_id
    assert marked.json()["data"]["reason"] == "滤芯更换"

    listed = await client.get(f"{API}/tank-maintenance")
    assert listed.status_code == 200


@pytest.mark.anyio
async def test_maintenance_delete_404(
    auth_client: AsyncClient,
    mock_db_service: None,
) -> None:
    missing = str(uuid.uuid4())
    deleted = await auth_client.delete(f"{API}/tank-maintenance/{missing}")
    assert deleted.status_code == 404


@pytest.mark.anyio
async def test_maintenance_rejects_empty_reason(
    auth_client: AsyncClient,
    mock_db_service: None,
) -> None:
    response = await auth_client.post(
        f"{API}/tank-maintenance",
        json={"tank_no": "302A", "reason": ""},
    )
    assert response.status_code == 422


@pytest.mark.anyio
async def test_batch_actuals_isolated_by_product() -> None:
    """同一批号在不同产品下各自独立（数据隔离），互不覆盖。"""
    from sqlalchemy import pool as sa_pool
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.core.config import get_settings
    from tests.db_safety import get_pytest_database_url

    engine = create_async_engine(
        get_pytest_database_url(get_settings()),
        poolclass=sa_pool.NullPool,
    )
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session:
            fa = await board.upsert_batch_actual(
                session, batch_no="FA-ISO", yield_kg=111, product_code="FA"
            )
            mc = await board.upsert_batch_actual(
                session, batch_no="FA-ISO", yield_kg=222, product_code="MC"
            )
            assert fa.id != mc.id
            fa_list = await board.list_batch_actuals(session, product_code="FA")
            mc_list = await board.list_batch_actuals(session, product_code="MC")
            assert [i.yield_kg for i in fa_list if i.batch_no == "FA-ISO"] == [111]
            assert [i.yield_kg for i in mc_list if i.batch_no == "FA-ISO"] == [222]
            # 清理
            await board.delete_batch_actual(session, fa)
            await board.delete_batch_actual(session, mc)
    finally:
        await engine.dispose()


@pytest.mark.anyio
async def test_service_persistence_roundtrip() -> None:
    """真库冒烟：检修标注 upsert → list → delete（自建会话，避免跨循环）。"""
    from sqlalchemy import pool as sa_pool
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.core.config import get_settings
    from tests.db_safety import get_pytest_database_url

    engine = create_async_engine(
        get_pytest_database_url(get_settings()),
        poolclass=sa_pool.NullPool,
    )
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session:
            item = await board.upsert_maintenance(
                session, tank_no="303A", reason="仪表校验"
            )
            assert item.tank_no == "303A"
            item_id = item.id

            # 同罐重复标记 → 更新
            again = await board.upsert_maintenance(
                session, tank_no="303A", reason="仪表校验-复查"
            )
            assert again.id == item_id
            assert again.reason == "仪表校验-复查"

            active = await board.list_active_maintenance(session)
            assert any(m.id == item_id for m in active)

            fetched = await board.get_maintenance(session, item_id)
            assert fetched is not None
            await board.delete_maintenance(session, fetched)
            assert await board.get_maintenance(session, item_id) is None

            # 看板加载：测试库无存档 → None（端点分支已覆盖消息）
            assert await board.load_latest_archive(session) is None
    finally:
        await engine.dispose()


@pytest.mark.anyio
async def test_board_block_missing_returns_coverage_hint(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
) -> None:
    """存档行解析不出周期块时提示补充排产表。"""
    monkeypatch.setattr(
        board,
        "load_archive_covering",
        AsyncMock(return_value=SimpleNamespace(rows=[["占位行"]], product_code="FA")),
    )
    res = await auth_client.get(f"{API}/fermentation-board?date=2026-09-01")
    assert res.status_code == 200
    assert res.json()["data"] is None
    assert "排产表未覆盖" in res.json()["message"]
    assert board.load_archive_covering.call_args.args[1] == date(2026, 9, 1)


@pytest.mark.anyio
async def test_board_returns_hint_when_payload_unbuildable(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
) -> None:
    """find_period_block 命中但 build_board 返回 None 时返回兜底提示。"""
    monkeypatch.setattr(
        board,
        "load_archive_covering",
        AsyncMock(
            return_value=SimpleNamespace(
                rows=[
                    [
                        "2026年08月27日～2026年09月26日103车间FA450T罐排产",
                        "",
                        "",
                    ]
                ],
                product_code="FA",
            )
        ),
    )
    monkeypatch.setattr(board, "build_board", MagicMock(return_value=None))
    res = await auth_client.get(f"{API}/fermentation-board")
    assert res.status_code == 200
    assert res.json()["data"] is None
    assert "排产 Excel" in res.json()["message"]


@pytest.mark.anyio
async def test_maintenance_release_success_path(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
) -> None:
    item = SimpleNamespace(
        id=uuid.uuid4(), tank_no="302A", reason="滤芯更换", expected_recovery_date=None
    )
    monkeypatch.setattr(board, "get_maintenance", AsyncMock(return_value=item))
    monkeypatch.setattr(board, "delete_maintenance", AsyncMock())
    res = await auth_client.delete(f"{API}/tank-maintenance/{item.id}")
    assert res.status_code == 200
    assert "已解除检修" in res.json()["message"]
    assert board.delete_maintenance.call_args.args[1] is item


@pytest.mark.anyio
async def test_month_capacity_requires_existing_archive(
    auth_client: AsyncClient,
    mock_db_service: None,
) -> None:
    """无存档时设置产能返回 400（夹具默认无存档）。"""
    res = await auth_client.post(
        f"{API}/fermentation-month-capacity",
        json={"planned_capacity_kg": 100000},
    )
    assert res.status_code == 400
    assert "尚未上传排产 Excel" in res.json()["message"]


# ═══════════════════ 工段数据权限（发酵/提炼） ═══════════════════


def _full_board_payload() -> dict[str, Any]:
    return {
        "now": "2026-09-11T12:00:00",
        "period": {
            "start": "2026-08-27",
            "end": "2026-09-26",
            "label": "8月27日～9月26日",
        },
        "kpis": {"month_planned": 31, "month_done_yield_kg": 449600.0},
        "tanks": [{"tank_no": "302A", "status": "running"}],
        "recent": [
            {
                "batch_no": "FA26233",
                "yield_kg": 100.0,
                "extract_kg": 88.0,
                "batch_yield_rate": 88.0,
            }
        ],
        "trend": {"batches": ["FA26233"], "outputs": [100.0]},
        "dumped_batches": [{"batch_no": "FA26233"}],
        "extraction": {
            "ferment_total_kg": 100.0,
            "extract_total_kg": 88.0,
            "rate_realtime": 88.0,
            "rate_paired": 88.0,
        },
        "alerts": [{"level": "info", "text": "车间运行正常，无待处理播报"}],
        "maintenance": [],
    }


@pytest.mark.anyio
async def test_board_hides_extraction_without_extract_permission(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
    stage_perms,
) -> None:
    """发酵岗：发酵模块全可见；提炼汇总与单批提炼字段不出接口。"""
    stage_perms(["production:fermentation-yield"])
    _patch_period(monkeypatch, date(2026, 8, 27), date(2026, 9, 26))
    monkeypatch.setattr(
        board, "build_board", MagicMock(return_value=_full_board_payload())
    )

    res = await auth_client.get(f"{API}/fermentation-board")
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["kpis"]["month_planned"] == 31
    assert data["tanks"][0]["tank_no"] == "302A"
    assert data["extraction"] is None
    assert data["recent"][0]["yield_kg"] == 100.0
    assert "extract_kg" not in data["recent"][0]
    assert "batch_yield_rate" not in data["recent"][0]


@pytest.mark.anyio
async def test_board_hides_fermentation_without_ferm_permission(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
    stage_perms,
) -> None:
    """提炼岗：仅提炼汇总可见，发酵模块字段不出接口。"""
    stage_perms(["production:extraction-yield"])
    _patch_period(monkeypatch, date(2026, 8, 27), date(2026, 9, 26))
    payload = _full_board_payload()
    payload["dumped_batches"][0]["yield_kg"] = 100.0
    payload["extraction_ledger"] = [
        {
            "batch_no": "FA26233",
            "dump_date": "2026-09-11",
            "yield_kg": 100.0,
            "extract_kg": 88.0,
        }
    ]
    schedule_alert = {"level": "warning", "text": "下周期排产尚未覆盖"}
    monkeypatch.setattr(
        board, "next_period_coverage_alert", AsyncMock(return_value=schedule_alert)
    )
    monkeypatch.setattr(board, "build_board", MagicMock(return_value=payload))
    monkeypatch.setattr(
        board,
        "get_month_setting",
        AsyncMock(return_value=SimpleNamespace(planned_capacity_kg=930000.0)),
    )
    # 「提炼已出成品」以成品日报为唯一数据源：返回当期日报记录
    monkeypatch.setattr(
        board, "sum_extraction_daily_reports", AsyncMock(return_value=[88.0])
    )

    res = await auth_client.get(f"{API}/fermentation-board")
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["kpis"] is None
    assert data["tanks"] == []
    assert data["recent"] == []
    assert data["trend"] is None
    assert data["maintenance"] == []
    assert data["month_planned_capacity_kg"] is None
    # 已放罐批次下拉属排产信息，提炼岗录入时同样需要
    assert data["dumped_batches"] == [{"batch_no": "FA26233"}]
    assert data["extraction"]["extract_total_kg"] == 88.0
    assert data["extraction"]["extract_batches"] == 1
    assert data["extraction_ledger"] == [
        {"batch_no": "FA26233", "dump_date": "2026-09-11", "extract_kg": 88.0}
    ]
    assert data["alerts"] == [schedule_alert]


@pytest.mark.anyio
async def test_board_full_view_with_both_permissions(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
    stage_perms,
) -> None:
    """领导（双权限）：全部数据可见。"""
    stage_perms(["production:fermentation-yield", "production:extraction-yield"])
    _patch_period(monkeypatch, date(2026, 8, 27), date(2026, 9, 26))
    monkeypatch.setattr(
        board, "build_board", MagicMock(return_value=_full_board_payload())
    )

    res = await auth_client.get(f"{API}/fermentation-board")
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["kpis"]["month_planned"] == 31
    assert data["extraction"]["rate_paired"] == 88.0
    assert data["recent"][0]["extract_kg"] == 88.0
    assert data["recent"][0]["batch_yield_rate"] == 88.0


@pytest.mark.anyio
async def test_board_carries_warehouse_inbound_for_extract_permission(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
    stage_perms,
) -> None:
    """提炼权限 + 已接入产品：看板携带当期仓储入库合计。"""
    stage_perms(["production:extraction-yield"])
    _patch_period(monkeypatch, date(2026, 8, 27), date(2026, 9, 26))
    monkeypatch.setattr(
        board, "build_board", MagicMock(return_value=_full_board_payload())
    )
    inbound_mock = AsyncMock(return_value=410490.0)
    monkeypatch.setattr(board, "get_warehouse_finished_inbound_kg", inbound_mock)

    res = await auth_client.get(f"{API}/fermentation-board?product=FA")
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["extract_finished_inbound_kg"] == 410490.0
    # 取数跟随所选扎帐周期与产品上下文
    assert inbound_mock.call_args.kwargs["product_code"] == "FA"
    assert inbound_mock.call_args.kwargs["period_start"] == date(2026, 8, 27)
    assert inbound_mock.call_args.kwargs["period_end"] == date(2026, 9, 26)


@pytest.mark.anyio
async def test_board_warehouse_inbound_hidden_without_extract_permission(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
    stage_perms,
) -> None:
    """无提炼权限：仓储入库合计不出接口（卡片本就不可见）。"""
    stage_perms(["production:fermentation-yield"])
    _patch_period(monkeypatch, date(2026, 8, 27), date(2026, 9, 26))
    monkeypatch.setattr(
        board, "build_board", MagicMock(return_value=_full_board_payload())
    )
    inbound_mock = AsyncMock(return_value=410490.0)
    monkeypatch.setattr(board, "get_warehouse_finished_inbound_kg", inbound_mock)

    res = await auth_client.get(f"{API}/fermentation-board?product=FA")
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["extract_finished_inbound_kg"] is None
    inbound_mock.assert_not_called()


@pytest.mark.anyio
async def test_board_warehouse_inbound_none_for_unwired_product(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
    stage_perms,
) -> None:
    """未接入产品（真实映射）：衔接函数返回 None，卡片维持待接入。"""
    stage_perms(["production:extraction-yield"])
    _patch_period(monkeypatch, date(2026, 8, 27), date(2026, 9, 26))
    monkeypatch.setattr(
        board, "build_board", MagicMock(return_value=_full_board_payload())
    )

    # MC 已接入（霉酚酸口径统一为 MC），改用未知代码验证跳过
    res = await auth_client.get(f"{API}/fermentation-board?product=XX")
    assert res.status_code == 200
    assert res.json()["data"]["extract_finished_inbound_kg"] is None


@pytest.mark.anyio
async def test_actuals_list_filters_stage_fields(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
    stage_perms,
) -> None:
    """历史数据列表按工段权限过滤字段。"""
    item = SimpleNamespace(
        id="x",
        batch_no="FA26232",
        dump_date=date(2026, 9, 9),
        inoculated_at=datetime(2026, 9, 8, 21, 30),
        dumped_at=datetime(2026, 9, 9, 10, 5),
        yield_kg=100.0,
        extract_kg=88.0,
        remark="染菌批",
    )
    monkeypatch.setattr(board, "list_batch_actuals", AsyncMock(return_value=[item]))

    stage_perms(["production:fermentation-yield"])
    ferm_view = await auth_client.get(f"{API}/fermentation-batch-actuals")
    row = ferm_view.json()["data"][0]
    assert row["yield_kg"] == 100.0
    assert row["inoculated_at"] == "2026-09-08T21:30:00"
    assert row["dumped_at"] == "2026-09-09T10:05:00"
    assert "extract_kg" not in row

    stage_perms(["production:extraction-yield"])
    extract_view = await auth_client.get(f"{API}/fermentation-batch-actuals")
    row = extract_view.json()["data"][0]
    assert "yield_kg" not in row
    # 实际时刻属发酵字段组，提炼岗不可见
    assert "inoculated_at" not in row
    assert "dumped_at" not in row
    assert row["extract_kg"] == 88.0
    assert row["batch_no"] == "FA26232"


@pytest.mark.anyio
async def test_upsert_rejects_cross_stage_field_writes(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
    stage_perms,
) -> None:
    """无对应工段权限时禁止写入对方字段（403），且不触达服务层。"""
    monkeypatch.setattr(board, "upsert_batch_actual", AsyncMock())
    body = {"batch_no": "FA26234", "yield_kg": 100.0}
    stage_perms(["production:extraction-yield"])
    denied = await auth_client.post(f"{API}/fermentation-batch-actuals", json=body)
    assert denied.status_code == 403
    assert "发酵" in denied.json()["message"]
    board.upsert_batch_actual.assert_not_called()

    stage_perms(["production:fermentation-yield"])
    denied = await auth_client.post(
        f"{API}/fermentation-batch-actuals",
        json={"batch_no": "FA26234", "extract_kg": 88.0},
    )
    assert denied.status_code == 403
    board.upsert_batch_actual.assert_not_called()


@pytest.mark.anyio
async def test_upsert_passes_provided_fields_and_filters_response(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
    stage_perms,
) -> None:
    """允许时按显式字段更新，响应按权限过滤。"""
    saved = SimpleNamespace(
        id="x",
        batch_no="FA26234",
        dump_date=None,
        inoculated_at=None,
        dumped_at=None,
        yield_kg=None,
        extract_kg=88.0,
        remark=None,
    )
    monkeypatch.setattr(board, "upsert_batch_actual", AsyncMock(return_value=saved))

    # 提炼岗只提交提炼字段 → 放行且 provided_fields 不含发酵字段
    stage_perms(["production:extraction-yield"])
    ok = await auth_client.post(
        f"{API}/fermentation-batch-actuals",
        json={"batch_no": "FA26234", "extract_kg": 88.0},
    )
    assert ok.status_code == 200
    kwargs = board.upsert_batch_actual.call_args.kwargs
    assert kwargs["provided_fields"] == {"extract_kg"}
    assert ok.json()["data"]["extract_kg"] == 88.0
    assert "yield_kg" not in ok.json()["data"]

    # 发酵岗提交发酵字段组 → 放行
    stage_perms(["production:fermentation-yield"])
    ok = await auth_client.post(
        f"{API}/fermentation-batch-actuals",
        json={"batch_no": "FA26234", "yield_kg": 100.0, "remark": "正常"},
    )
    assert ok.status_code == 200
    kwargs = board.upsert_batch_actual.call_args.kwargs
    assert kwargs["provided_fields"] == {"yield_kg", "remark"}


@pytest.mark.anyio
async def test_upsert_rejects_empty_stage_fields(
    auth_client: AsyncClient,
    mock_db_service: None,
) -> None:
    """只有批号、无任何产量字段时拒绝保存。"""
    res = await auth_client.post(
        f"{API}/fermentation-batch-actuals", json={"batch_no": "FA26234"}
    )
    assert res.status_code == 400
    assert "产量字段" in res.json()["message"]


@pytest.mark.anyio
async def test_partial_upsert_preserves_other_stage_data() -> None:
    """真库冒烟：按 provided_fields 部分更新，跨工段数据互不清除。"""
    from sqlalchemy import pool as sa_pool
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.core.config import get_settings
    from tests.db_safety import get_pytest_database_url

    engine = create_async_engine(
        get_pytest_database_url(get_settings()),
        poolclass=sa_pool.NullPool,
    )
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session:
            # 提炼岗视角：仅录提炼成品
            item = await board.upsert_batch_actual(
                session,
                batch_no="FA-STAGE",
                extract_kg=88.0,
                provided_fields={"extract_kg"},
            )
            assert item.extract_kg == 88.0
            assert item.yield_kg is None

            # 发酵岗视角：仅录放罐产量 → 提炼数据保留
            item = await board.upsert_batch_actual(
                session,
                batch_no="FA-STAGE",
                yield_kg=100.0,
                provided_fields={"yield_kg"},
            )
            assert item.yield_kg == 100.0
            assert item.extract_kg == 88.0

            # 不传 provided_fields 保持旧的全量替换语义
            item = await board.upsert_batch_actual(
                session,
                batch_no="FA-STAGE",
                dump_date=date(2026, 9, 11),
                yield_kg=95.0,
                remark="复核",
            )
            assert item.yield_kg == 95.0
            assert item.extract_kg is None

            await board.delete_batch_actual(session, item)
    finally:
        await engine.dispose()


@pytest.mark.anyio
async def test_board_appends_next_period_schedule_alert(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
) -> None:
    """周期剩 ≤3 天且无存档覆盖下一周期 → 看板播报追加【排产】提醒。"""
    today = datetime.now().date()
    _patch_period(monkeypatch, today - timedelta(days=27), today + timedelta(days=2))
    monkeypatch.setattr(
        board,
        "build_board",
        MagicMock(return_value={"kpis": {}, "period": {}, "alerts": []}),
    )
    # 第 1 次调用命中当前周期存档；第 2 次（下周期覆盖检查）无存档
    monkeypatch.setattr(
        board,
        "load_archive_covering",
        AsyncMock(side_effect=[SimpleNamespace(rows=[]), None]),
    )

    response = await auth_client.get(f"{API}/fermentation-board")
    assert response.status_code == 200
    texts = [a["text"] for a in response.json()["data"]["alerts"]]
    assert any(t.startswith("【排产】") for t in texts)


@pytest.mark.anyio
async def test_board_no_schedule_alert_when_next_period_covered(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
) -> None:
    """下一周期已有存档覆盖（如竖排多月块文件）→ 不播【排产】提醒。"""
    today = datetime.now().date()
    _patch_period(monkeypatch, today - timedelta(days=27), today + timedelta(days=2))
    monkeypatch.setattr(
        board,
        "build_board",
        MagicMock(return_value={"kpis": {}, "period": {}, "alerts": []}),
    )
    monkeypatch.setattr(
        board,
        "load_archive_covering",
        AsyncMock(return_value=SimpleNamespace(rows=[])),
    )

    response = await auth_client.get(f"{API}/fermentation-board")
    assert response.status_code == 200
    texts = [a["text"] for a in response.json()["data"]["alerts"]]
    assert all(not t.startswith("【排产】") for t in texts)


@pytest.mark.anyio
async def test_board_appends_todo_alerts_for_current_period(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
) -> None:
    """当前周期：换表后没补录原因的变动、漏录的进罐各播一条，处理完自然消失。"""
    today = datetime.now().date()
    _patch_period(monkeypatch, today - timedelta(days=5), today + timedelta(days=20))
    # 板上原本只有"运行正常"的兜底文案：有待处理提示时让位
    monkeypatch.setattr(
        board, "build_board", MagicMock(return_value=_full_board_payload())
    )
    monkeypatch.setattr(
        schedule_todo_service,
        "list_open_changes",
        AsyncMock(
            return_value=[
                {
                    "event_date": today.isoformat(),
                    "batch_no": "FA26314",
                    "recorded_at": f"{today.isoformat()}T01:30:00",
                    "recorded_by_name": "秦佳豪",
                    "repeat": 2,
                }
            ]
        ),
    )
    monkeypatch.setattr(
        schedule_todo_service,
        "list_missing_inoculations",
        AsyncMock(
            return_value=[
                {"event_date": today.isoformat(), "batch_no": "FA26315"},
                {"event_date": today.isoformat(), "batch_no": "FA26316"},
            ]
        ),
    )

    response = await auth_client.get(f"{API}/fermentation-board")

    assert response.status_code == 200
    alerts = response.json()["data"]["alerts"]
    day = f"{today:%m-%d}"
    assert [a["text"] for a in alerts] == [
        f"【换表】{day} 共 2 处排产变动待补录原因（秦佳豪 {day} 01:30 换的表）",
        f"【待补录】{day} 安排进罐的 FA26315、FA26316 没有进罐记录，也没登记原因",
    ]
    assert all(a["level"] == "warn" for a in alerts)
    # 最新存档由看板端点复用，不重复查库
    archive = schedule_todo_service.list_missing_inoculations.await_args.kwargs[
        "archive"
    ]
    assert archive is board.load_archive_covering.return_value


@pytest.mark.anyio
async def test_board_keeps_fallback_text_when_nothing_is_open(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
) -> None:
    """没有待处理事项时播报原样不变。"""
    today = datetime.now().date()
    _patch_period(monkeypatch, today - timedelta(days=5), today + timedelta(days=20))
    monkeypatch.setattr(
        board, "build_board", MagicMock(return_value=_full_board_payload())
    )

    response = await auth_client.get(f"{API}/fermentation-board")

    assert response.json()["data"]["alerts"] == [
        {"level": "info", "text": board.NO_ALERT_TEXT}
    ]


@pytest.mark.anyio
async def test_board_historical_view_has_no_todo_alerts(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
) -> None:
    """历史回看不提示待处理事项（提示只针对正在过的这个周期）。"""
    _patch_period(monkeypatch, date(2026, 4, 27), date(2026, 5, 26))
    monkeypatch.setattr(
        board, "build_board", MagicMock(return_value=_full_board_payload())
    )

    response = await auth_client.get(f"{API}/fermentation-board?date=2026-05-10")

    assert response.status_code == 200
    assert response.json()["data"]["is_current_period"] is False
    schedule_todo_service.list_open_changes.assert_not_awaited()
    schedule_todo_service.list_missing_inoculations.assert_not_awaited()


@pytest.mark.anyio
async def test_production_summary_endpoint_returns_payload(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
) -> None:
    payload = {"period": None, "rows": [{"product_code": "MC"}]}
    monkeypatch.setattr(
        board, "build_production_summary", AsyncMock(return_value=payload)
    )
    res = await auth_client.get(f"{API}/production-summary?date=2026-09-15")
    assert res.status_code == 200
    assert res.json()["data"] == payload
    kwargs = board.build_production_summary.call_args.kwargs
    assert kwargs["has_ferm"] is True
    assert kwargs["has_extract"] is True
    assert str(kwargs["ref_date"]) == "2026-09-15"
    # 漏录/进度/排产告警按真实今天门控（回看历史月不播旧账）。
    # 端点口径为北京时间：CI（UTC）在 16:00～24:00 窗口与北京日期相差一天，
    # 期望值必须同用北京时区，否则跨日窗口必挂。
    beijing = timezone(timedelta(hours=8))
    assert kwargs["today"] == datetime.now(beijing).date()


@pytest.mark.anyio
async def test_fermentation_board_without_archive_returns_unified_skeleton(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
) -> None:
    """无排产存档：返回未覆盖骨架，提炼入库按统一扎帐周期（27日～26日）。"""
    monkeypatch.setattr(
        board,
        "get_warehouse_finished_inbound_kg",
        AsyncMock(return_value=7920.0),
    )
    res = await auth_client.get(f"{API}/fermentation-board?product=TY")
    assert res.status_code == 200
    assert res.json()["message"].startswith("尚未上传覆盖")
    data = res.json()["data"]
    assert data is not None
    assert data["covered"] is False
    # 发酵段无数据
    assert data["kpis"] is None
    assert data["tanks"] == []
    # 统一扎帐周期边界（27日～26日）+ 仓储入库合计
    assert data["period"] is not None
    assert data["period"]["start"].endswith("-27")
    assert data["period"]["end"].endswith("-26")
    assert data["extract_finished_inbound_kg"] == 7920.0
    # 入库取数按统一周期区间调用（当前周期随北京日期推导：
    # 27 日及以后属下个周期，周期末为下月 26 日，否则当月 26 日）
    board.get_warehouse_finished_inbound_kg.assert_awaited_once()
    kwargs = board.get_warehouse_finished_inbound_kg.call_args.kwargs
    now_bj = datetime.now(timezone(timedelta(hours=8)))
    if now_bj.day >= 27:
        if now_bj.month == 12:
            year, month = now_bj.year + 1, 1
        else:
            year, month = now_bj.year, now_bj.month + 1
    else:
        year, month = now_bj.year, now_bj.month
    assert str(kwargs["period_end"]) == f"{year:04d}-{month:02d}-26"


@pytest.mark.anyio
async def test_line_status_events_endpoint_returns_timeline(
    auth_client: AsyncClient,
    monkeypatch: Any,
) -> None:
    """停产时间线端点：事件按序返回；未知产品 400。"""
    events = [
        SimpleNamespace(
            product_code="LV",
            halted=True,
            reason="转产",
            operator_name="张三",
            created_at=datetime(2026, 9, 21, 10, 0, 0, tzinfo=UTC),
        )
    ]
    list_mock = AsyncMock(return_value=events)
    monkeypatch.setattr(board, "list_line_halt_events", list_mock)
    response = await auth_client.get(f"{API}/production-line-status/events?product=LV")
    assert response.status_code == 200
    body = response.json()
    assert body["code"] == 200
    [event] = body["data"]["events"]
    assert event["product_code"] == "LV"
    assert event["halted"] is True
    assert event["reason"] == "转产"
    assert event["operator_name"] == "张三"
    assert event["created_at"].startswith("2026-09-21T10:00")
    assert list_mock.call_args.kwargs["product_code"] == "LV"

    rejected = await auth_client.get(f"{API}/production-line-status/events?product=XX")
    assert rejected.status_code == 400


@pytest.mark.anyio
async def test_set_line_status_records_reason_and_latest_events(
    auth_client: AsyncClient,
    monkeypatch: Any,
) -> None:
    """设置停产：原因/操作人透传服务层并写入审计；状态列表带最近事件。"""
    captured: dict[str, Any] = {}

    async def _fake_set(
        session: Any,
        *,
        product_code: str,
        halted: bool,
        updated_by: Any = None,
        reason: str | None = None,
        operator_name: str | None = None,
    ) -> Any:
        captured.update(
            product_code=product_code,
            halted=halted,
            updated_by=updated_by,
            reason=reason,
            operator_name=operator_name,
        )
        return SimpleNamespace(
            id=uuid.uuid4(), product_code=product_code, halted=halted
        )

    monkeypatch.setattr(board, "set_line_halted", _fake_set)
    from app.modules.production import fermentation_board_api as board_api

    monkeypatch.setattr(board_api, "record_audit_log", AsyncMock())
    monkeypatch.setattr(
        board,
        "get_line_halted_map",
        AsyncMock(return_value={"LV": True}),
    )
    monkeypatch.setattr(
        board,
        "latest_line_halt_events",
        AsyncMock(
            return_value={
                "LV": SimpleNamespace(
                    product_code="LV",
                    halted=True,
                    reason="转产",
                    operator_name="张三",
                    created_at=datetime(2026, 9, 21, 10, 0, 0),
                )
            }
        ),
    )

    marked = await auth_client.post(
        f"{API}/production-line-status?product=LV",
        json={"halted": True, "reason": " 转产美伐 "},
    )
    assert marked.status_code == 200
    assert marked.json()["data"] == {"product_code": "LV", "halted": True}
    # 原因必填且去空格后透传；操作人取当前用户姓名
    assert captured["reason"] == "转产美伐"
    assert captured["operator_name"] == "看板测试用户"
    assert captured["halted"] is True

    # 原因缺失或全空白 → 422（时间线必须可追溯原因）
    no_reason = await auth_client.post(
        f"{API}/production-line-status?product=LV",
        json={"halted": True},
    )
    assert no_reason.status_code == 422
    blank_reason = await auth_client.post(
        f"{API}/production-line-status?product=LV",
        json={"halted": True, "reason": "   "},
    )
    assert blank_reason.status_code == 422

    listed = await auth_client.get(f"{API}/production-line-status")
    assert listed.status_code == 200
    data = listed.json()["data"]
    assert data["halted"] == ["LV"]
    assert data["latest_events"]["LV"]["reason"] == "转产"


@pytest.mark.anyio
async def test_upsert_inoculate_confirm_path(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
    stage_perms,
) -> None:
    """罐状态「确认移种」：仅批号 + 实际移种时刻即可保存（秒截断到分钟）。"""
    saved = SimpleNamespace(
        id="x",
        batch_no="FA26232",
        dump_date=None,
        inoculated_at=datetime(2026, 9, 8, 21, 30),
        dumped_at=None,
        yield_kg=None,
        extract_kg=None,
        remark=None,
    )
    monkeypatch.setattr(board, "upsert_batch_actual", AsyncMock(return_value=saved))

    stage_perms(["production:fermentation-yield"])
    res = await auth_client.post(
        f"{API}/fermentation-batch-actuals",
        json={
            "batch_no": "FA26232",
            "inoculated_at": "2026-09-08T21:30:27.123",
        },
    )
    assert res.status_code == 200
    kwargs = board.upsert_batch_actual.call_args.kwargs
    # 只显式给出实际移种时刻 → 部分更新不触碰产量/放罐日期
    assert kwargs["provided_fields"] == {"inoculated_at"}
    assert kwargs["inoculated_at"] == datetime(2026, 9, 8, 21, 30)
    assert res.json()["data"]["inoculated_at"] == "2026-09-08T21:30:00"


@pytest.mark.anyio
async def test_upsert_rejects_actual_times_without_ferm_permission(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
    stage_perms,
) -> None:
    """实际移种/放罐时刻挂发酵权限：提炼岗写入 → 403 且不触达服务层。"""
    monkeypatch.setattr(board, "upsert_batch_actual", AsyncMock())
    stage_perms(["production:extraction-yield"])

    denied_inoculate = await auth_client.post(
        f"{API}/fermentation-batch-actuals",
        json={"batch_no": "FA26234", "inoculated_at": "2026-09-08T21:30:00"},
    )
    assert denied_inoculate.status_code == 403
    board.upsert_batch_actual.assert_not_called()

    denied_dump = await auth_client.post(
        f"{API}/fermentation-batch-actuals",
        json={"batch_no": "FA26234", "dumped_at": "2026-09-09T10:00:00"},
    )
    assert denied_dump.status_code == 403
    board.upsert_batch_actual.assert_not_called()


@pytest.mark.anyio
async def test_upsert_yield_entry_with_dumped_at(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
    stage_perms,
) -> None:
    """产量录入顺带实际放罐时刻：与发酵字段同组提交、秒截断。"""
    saved = SimpleNamespace(
        id="x",
        batch_no="FA26232",
        dump_date=date(2026, 9, 9),
        inoculated_at=None,
        dumped_at=datetime(2026, 9, 9, 10, 5),
        yield_kg=100.0,
        extract_kg=None,
        remark=None,
    )
    monkeypatch.setattr(board, "upsert_batch_actual", AsyncMock(return_value=saved))

    stage_perms(["production:fermentation-yield"])
    res = await auth_client.post(
        f"{API}/fermentation-batch-actuals",
        json={
            "batch_no": "FA26232",
            "dump_date": "2026-09-09",
            "yield_kg": 100.0,
            "dumped_at": "2026-09-09T10:05:41",
        },
    )
    assert res.status_code == 200
    kwargs = board.upsert_batch_actual.call_args.kwargs
    assert kwargs["provided_fields"] == {"dump_date", "yield_kg", "dumped_at"}
    assert kwargs["dumped_at"] == datetime(2026, 9, 9, 10, 5)
    data = res.json()["data"]
    assert data["dumped_at"] == "2026-09-09T10:05:00"
    assert data["yield_kg"] == 100.0


class _FixedClock(datetime):
    """把看板接口的"现在"定在排产样例的周期内（2026-08-28 12:00，北京时间）。"""

    @classmethod
    def now(cls, tz: Any = None) -> _FixedClock:
        return cls(2026, 8, 28, 12, 0, tzinfo=tz)


@pytest.mark.anyio
async def test_board_counts_frozen_and_rescheduled_dump_once(
    auth_client: AsyncClient, mock_db_service: None, monkeypatch: Any
) -> None:
    monkeypatch.setattr(board_api, "datetime", _FixedClock)
    rows = _mini_rows()
    rows[9][3], rows[10][3], rows[11][3] = "FA-PREV", "303A", "10:00"
    monkeypatch.setattr(
        board,
        "load_archive_covering",
        AsyncMock(return_value=SimpleNamespace(rows=rows)),
    )
    actual = SimpleNamespace(
        id=uuid.uuid4(),
        batch_no="FA-PREV",
        dump_date=date(2026, 8, 27),
        dumped_at=datetime(2026, 8, 27, 10),
        inoculated_at=None,
        yield_kg=36526.32,
        extract_kg=None,
        remark=None,
    )
    monkeypatch.setattr(board, "list_batch_actuals", AsyncMock(return_value=[actual]))
    response = await auth_client.get(f"{API}/fermentation-board?product=FA")
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["kpis"]["month_planned"] == 2
    assert data["kpis"]["month_done_planned"] == 1
    assert data["kpis"]["month_done_yield_kg"] == 36526.32
    assert [(r["batch_no"], r["dump_date"], r["tank_no"]) for r in data["recent"]] == [
        ("FA-PREV", "2026-08-27", "302A")
    ]
    assert data["batch_timeline"] is True


@pytest.mark.anyio
async def test_rescheduled_fa_across_periods_uses_recorded_period_and_tank(
    auth_client: AsyncClient,
    db_session: AsyncSession,
    mock_db_service: None,
    monkeypatch: Any,
) -> None:
    class OctoberClock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> OctoberClock:
            return cls(2026, 10, 15, 12, tzinfo=tz)

    monkeypatch.setattr(board_api, "datetime", OctoberClock)
    batch = f"FA-{uuid.uuid4().hex[:10]}"
    first, second = _mini_rows(), _mini_rows()
    first[9][2:] = [batch, "", "", ""]
    second[0][0] = "2026年09月27日～2026年10月26日"
    second[9][2:] = [batch, "", "", ""]
    second[10][2] = "303A"
    archive = SimpleNamespace(rows=first + second)
    actual = board.FermentationBatchActual(
        product_code="FA", batch_no=batch, dump_date=date(2026, 9, 27), yield_kg=12.5
    )
    db_session.add(actual)
    await db_session.flush()
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db_session)
    monkeypatch.setattr(board, "load_archive_covering", AsyncMock(return_value=archive))
    monkeypatch.setattr(board, "load_latest_archive", AsyncMock(return_value=archive))
    # 上期接口只读取上期实绩，仍须识别已经挪到下期的同一批。
    before = await auth_client.get(f"{API}/fermentation-board?date=2026-09-15")
    assert before.status_code == 200
    assert before.json()["data"]["kpis"]["month_planned"] == 0
    assert before.json()["data"]["recent"] == []
    monkeypatch.setattr(board, "list_batch_actuals", AsyncMock(return_value=[actual]))
    after = await auth_client.get(f"{API}/fermentation-board?date=2026-10-15")
    assert after.status_code == 200
    assert after.json()["data"]["kpis"]["month_planned"] == 1
    assert after.json()["data"]["kpis"]["month_done_yield_kg"] == 12.5
    assert after.json()["data"]["recent"][0]["tank_no"] == "303A"
    records = await auth_client.get(f"{API}/fermentation-batch-actuals?product=FA")
    assert records.status_code == 200
    assert records.json()["data"][0]["tank_no"] == "303A"


@pytest.mark.anyio
async def test_board_carries_batch_timeline_rows(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
) -> None:
    """批次实时状态：按排产样例算出在途批次，挂上该批发酵罐的罐状态行。

    罐状态、KPI 仍由原管线产出，不受影响。
    """
    monkeypatch.setattr(board_api, "datetime", _FixedClock)
    monkeypatch.setattr(
        board,
        "load_archive_covering",
        AsyncMock(return_value=SimpleNamespace(rows=_mini_rows())),
    )

    response = await auth_client.get(f"{API}/fermentation-board")

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["batch_timeline"] is True
    # FA-S2 / FA-S3 距接种超过 24 小时；FA-PREV 只有放罐、没有批次起点
    assert [row["batch_no"] for row in data["batches"]] == [
        "FA-S0",
        "FA-M0",
        "FA-S1",
        "FA-M1",
    ]
    assert [row["stage"] for row in data["batches"]] == ["seed", "ferment", None, None]
    running = data["batches"][1]
    assert running["ferment"]["tank_no"] == "302A"
    # 302A 当前就在跑这一批：罐状态行原样挂上，供操作按钮沿用其条件
    assert running["tank"]["status"] == "running"
    assert running["tank"]["batch_no"] == "FA-M0"
    assert running["cultured_hours"] == 15.0
    # 罐状态与 KPI 仍是原管线的产出
    assert [tank["tank_no"] for tank in data["tanks"]] == ["302A", "303A", "304A"]
    assert data["tanks"][0]["batch_no"] == "FA-M0"
    assert data["kpis"]["month_planned"] == 2
    # 异常登记按当前周期前后各放宽两个月查询
    call = schedule_anomaly_service.list_anomalies_for_export.await_args
    assert call.kwargs["product_code"] == "FA"
    assert call.kwargs["date_from"] == date(2026, 6, 28)
    assert call.kwargs["date_to"] == date(2026, 11, 25)


@pytest.mark.anyio
async def test_board_preview_does_not_change_kpis(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
) -> None:
    """8 月 28 日中午，次日中午接种的批次开始显示，发酵指标不变。"""
    monkeypatch.setattr(board_api, "datetime", _FixedClock)
    rows = _mini_rows()
    monkeypatch.setattr(
        board,
        "load_archive_covering",
        AsyncMock(return_value=SimpleNamespace(rows=rows)),
    )
    rows[5][4] = "12:01"
    before = await auth_client.get(f"{API}/fermentation-board")
    assert before.status_code == 200
    baseline = before.json()["data"]
    assert all(row["batch_no"] != "FA-S2" for row in baseline["batches"])

    rows[5][4] = "12:00"
    response = await auth_client.get(f"{API}/fermentation-board")
    assert response.status_code == 200
    data = response.json()["data"]
    pending = data["batches"][-1]
    assert pending["batch_no"] == "FA-S2"
    assert pending["stage"] is None
    assert pending["cultured_hours"] is None
    assert data["kpis"] == baseline["kpis"]
    assert data["trend"] == baseline["trend"]


@pytest.mark.anyio
async def test_board_keeps_tank_view_for_product_without_stage_order(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
) -> None:
    """产品还没定义批次阶段顺序：即使排产解析出了安排事件，也不给批次时间线。

    前端据此继续按罐展示，不会出现"批次表为空、罐状态又看不到"。
    """
    monkeypatch.setattr(board_api, "datetime", _FixedClock)
    monkeypatch.setattr(
        board,
        "load_archive_covering",
        AsyncMock(return_value=SimpleNamespace(rows=_mini_rows())),
    )
    # 模拟"排产解析先接入、阶段顺序后补"：让 TY 也解析出安排事件
    fa_plan = board_api.schedule_planned_events.planned_events("FA", _mini_rows())
    monkeypatch.setattr(
        board_api.schedule_planned_events,
        "planned_events",
        lambda product_code, rows: fa_plan,
    )

    response = await auth_client.get(
        f"{API}/fermentation-board", params={"product": "TY"}
    )

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["batch_timeline"] is False
    assert data["batches"] == []
    # 罐状态照常给出
    assert [tank["tank_no"] for tank in data["tanks"]] == ["302A", "303A", "304A"]


@pytest.mark.anyio
async def test_board_hides_batch_timeline_without_fermentation_permission(
    auth_client: AsyncClient,
    mock_db_service: None,
    monkeypatch: Any,
    stage_perms,
) -> None:
    """只看提炼的岗位：按批号数据与罐状态一样不出接口。"""
    monkeypatch.setattr(board_api, "datetime", _FixedClock)
    monkeypatch.setattr(
        board,
        "load_archive_covering",
        AsyncMock(return_value=SimpleNamespace(rows=_mini_rows())),
    )
    stage_perms(["production:extraction-yield"])

    response = await auth_client.get(f"{API}/fermentation-board")

    data = response.json()["data"]
    assert data["tanks"] == []
    assert data["batches"] == []
    assert data["batch_timeline"] is False
    schedule_anomaly_service.list_anomalies_for_export.assert_not_awaited()
