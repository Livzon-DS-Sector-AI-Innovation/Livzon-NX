"""排产按日期汇总端点集成测试。

真实路由 + mock 汇总服务：覆盖响应结构、入参校验 400/422、
按产品可见范围 403 与 Excel 导出。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

import app.modules.production.schedule_anomaly_api as anomaly_api
from app.core.database import get_db
from app.main import app
from app.platform.identity.deps import get_current_user
from app.platform.identity.models import User

API_PREFIX = "/api/v1/production/schedule-anomalies/daily"
QUERY = "product=FA&date_from=2026-12-01&date_to=2026-12-07"


@pytest.fixture
async def auth_client(client: AsyncClient) -> AsyncIterator[AsyncClient]:
    async def _override_current_user() -> User:
        return User(
            id=uuid.uuid4(),
            name="按日期汇总测试用户",
            username=f"daily-api-{uuid.uuid4().hex[:10]}",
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


def _summary() -> dict[str, Any]:
    """一天的汇总样例：一条带变动的安排 + 一条未说明的变动 + 一条异常登记。"""
    return {
        "product_code": "FA",
        "date_from": "2026-12-01",
        "date_to": "2026-12-07",
        "plan_uploaded_at": "2026-12-01T08:00:00+00:00",
        "batches": [],
        "days": [
            {
                "date": "2026-12-01",
                "status": "pending",
                "status_label": "待补录",
                "actuals": [],
                "events": [
                    {
                        "stage": "ferment",
                        "stage_label": "发酵",
                        "batch_no": "FA26314",
                        "tank_no": None,
                        "planned_time": "21:00",
                        "change_kind": "removed",
                        "change_label": "减批",
                        "moved_from": None,
                        "actual_inoculated_at": None,
                        "actual_dumped_at": None,
                        "actual_missing": False,
                        "yield_kg": None,
                    }
                ],
                "changes": [
                    {
                        "id": str(uuid.uuid4()),
                        "event_date": "2026-12-01",
                        "stage": "ferment",
                        "stage_label": "发酵",
                        "batch_no": "FA26314",
                        "tank_no": "303A",
                        "change_kind": "removed",
                        "change_label": "减批",
                        "new_tank_no": None,
                        "old_at": "2026-12-01T21:00:00",
                        "new_at": None,
                        "explained": False,
                        "restored": False,
                        "recorded_at": "2026-12-01T08:00:00+00:00",
                        "recorded_by_name": "排产员",
                    }
                ],
                "anomalies": [
                    {
                        "id": str(uuid.uuid4()),
                        "product_code": "FA",
                        "batch_no": None,
                        "tank_no": "303A",
                        "stage": None,
                        "stage_label": None,
                        "anomaly_type": "other",
                        "anomaly_type_label": "其他",
                        "event_date": "2026-12-01",
                        "reason": "罐体检查",
                        "remark": None,
                        "created_by_name": "标记人",
                        "updated_by_name": None,
                        "voided_at": None,
                        "void_reason": None,
                        "created_at": "2026-12-01T09:00:00+00:00",
                        "updated_at": "2026-12-01T09:00:00+00:00",
                    }
                ],
            }
        ],
        "summary": {
            "status_counts": {
                "pending": 1,
                "explained": 0,
                "registered": 0,
                "normal": 0,
                "blank": 0,
            },
            "pending_days": 1,
            "change_count": 1,
            "anomaly_count": 1,
        },
    }


@pytest.fixture
def no_real_db(monkeypatch: Any) -> None:
    """HTTP 层不触碰数据库：mock get_db 与汇总服务。"""
    monkeypatch.setattr(
        anomaly_api.schedule_todo_service,
        "list_missing_inoculations",
        AsyncMock(return_value=[]),
    )
    service = anomaly_api.schedule_daily_service

    async def _override_get_db() -> AsyncIterator[AsyncSession]:
        yield AsyncMock(spec=AsyncSession)

    app.dependency_overrides[get_db] = _override_get_db
    monkeypatch.setattr(
        service,
        "build_daily_summary",
        AsyncMock(return_value=_summary(), name="summary"),
    )
    monkeypatch.setattr(
        service, "build_daily_workbook", lambda days: b"PKfake-daily-xlsx"
    )
    try:
        yield
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.anyio
async def test_daily_returns_days_with_plan_changes_and_anomalies(
    auth_client: AsyncClient, no_real_db: None
) -> None:
    response = await auth_client.get(f"{API_PREFIX}?{QUERY}")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["code"] == 200
    data = body["data"]
    assert (data["product_code"], data["date_from"], data["date_to"]) == (
        "FA",
        "2026-12-01",
        "2026-12-07",
    )
    assert data["summary"]["pending_days"] == 1
    day = data["days"][0]
    assert (day["date"], day["status"], day["status_label"]) == (
        "2026-12-01",
        "pending",
        "待补录",
    )
    assert day["events"][0]["change_label"] == "减批"
    assert day["events"][0]["actual_missing"] is False
    assert day["changes"][0]["recorded_by_name"] == "排产员"
    assert day["anomalies"][0]["reason"] == "罐体检查"

    call = anomaly_api.schedule_daily_service.build_daily_summary.await_args
    assert call.kwargs["product_code"] == "FA"
    assert call.kwargs["date_from"] == date(2026, 12, 1)
    assert call.kwargs["date_to"] == date(2026, 12, 7)
    # "今天"由接口按北京时间给出，汇总据此判断哪些安排日已经过去
    beijing_today = datetime.now(timezone(timedelta(hours=8))).date()
    assert abs((call.kwargs["today"] - beijing_today).days) <= 1


@pytest.mark.anyio
async def test_daily_rejects_reversed_or_too_long_range(
    auth_client: AsyncClient, no_real_db: None
) -> None:
    reversed_range = await auth_client.get(
        f"{API_PREFIX}?product=FA&date_from=2026-12-09&date_to=2026-12-01"
    )
    assert reversed_range.status_code == 400
    assert "开始日期不能晚于结束日期" in reversed_range.json()["message"]

    too_long = await auth_client.get(
        f"{API_PREFIX}?product=FA&date_from=2026-01-01&date_to=2026-12-31"
    )
    assert too_long.status_code == 400
    assert "一次最多查询" in too_long.json()["message"]
    anomaly_api.schedule_daily_service.build_daily_summary.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("query", ["", "&batch_no=26246"])
async def test_daily_without_dates_or_tanks(
    auth_client: AsyncClient, no_real_db: None, query: str
) -> None:
    response = await auth_client.get(f"{API_PREFIX}?product=MC{query}")
    assert response.status_code == 200
    call = anomaly_api.schedule_daily_service.build_daily_summary.await_args
    assert call.kwargs["product_code"] == "MC"
    assert call.kwargs["date_from"] is None and call.kwargs["date_to"] is None


@pytest.mark.anyio
async def test_tank_only_query_includes_unassigned_anomaly(
    auth_client: AsyncClient, no_real_db: None
) -> None:
    result = await auth_client.get(f"{API_PREFIX}?product=FA&tank_no=303a")
    assert result.status_code == 200
    day = result.json()["data"]["days"][0]
    assert day["anomalies"][0]["tank_no"] == "303A"
    assert day["status"] == "registered"
    call = anomaly_api.schedule_daily_service.build_daily_summary.await_args
    assert call.kwargs["tank_history"] and call.kwargs["date_from"] is None


@pytest.mark.anyio
async def test_daily_requires_both_dates(
    auth_client: AsyncClient, no_real_db: None
) -> None:
    response = await auth_client.get(f"{API_PREFIX}?product=FA&date_from=2026-12-01")

    assert response.status_code == 422
    anomaly_api.schedule_daily_service.build_daily_summary.assert_not_awaited()


@pytest.mark.anyio
async def test_daily_rejects_product_outside_visible_sections(
    auth_client: AsyncClient, no_real_db: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """回归：只开放 FA 的用户不能看 MC 的按日期汇总，后端直接 403。"""
    monkeypatch.setattr(
        anomaly_api,
        "current_page_visible_sections",
        SimpleNamespace(get=lambda: ["FA"]),
    )

    response = await auth_client.get(
        f"{API_PREFIX}?product=MC&date_from=2026-12-01&date_to=2026-12-07"
    )

    assert response.status_code == 403
    anomaly_api.schedule_daily_service.build_daily_summary.assert_not_awaited()


@pytest.mark.anyio
async def test_daily_export_streams_xlsx(
    auth_client: AsyncClient, no_real_db: None
) -> None:
    response = await auth_client.get(f"{API_PREFIX}/export?{QUERY}")

    assert response.status_code == 200, response.text
    assert response.content[:2] == b"PK"
    assert (
        response.headers["content-type"]
        == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert "20261201_20261207" in response.headers["content-disposition"]
    assert anomaly_api.schedule_daily_service.build_daily_summary.await_count == 1


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("scope", "products", "allowed"),
    [
        ("all", ["FA"], True),
        ("production_fermentation", None, True),
        ("production_extraction", ["FA"], False),
        ("all", ["MC"], False),
    ],
)
async def test_actuals_follow_product_and_stage_permissions(
    scope: str,
    products: list[str] | None,
    allowed: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    grant = SimpleNamespace(
        page_key="production:overview",
        permissions=["query"],
        visible_sections=products,
        data_scope=SimpleNamespace(scope_type=scope),
        source="user",
    )
    workshop_grant = SimpleNamespace(
        page_key="production:batches:workshop-103:ws103-phenylalanine",
        permissions=["query"],
    )
    monkeypatch.setattr(
        anomaly_api.PagePermissionService,
        "effective_grants",
        AsyncMock(return_value=[grant, workshop_grant]),
    )
    assert (
        await anomaly_api._can_read_batch_actuals(AsyncMock(), User(role="user"), "FA")
        is allowed
    )
