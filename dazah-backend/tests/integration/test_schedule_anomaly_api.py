"""排产异常记录端点集成测试。

- HTTP 层：真实路由 + mock 服务层 DB 调用（沿用排产存档接口测试模式）；
- 覆盖列表分页契约、按日期新增、修改、作废、入参校验 400/422、状态冲突 409、
  按产品可见范围 403 与响应结构。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

import app.modules.production.schedule_anomaly_api as anomaly_api
from app.core.database import get_db
from app.main import app
from app.modules.production.schedule_anomaly_models import ScheduleAnomalyRecord
from app.modules.production.schedule_anomaly_service import AnomalyRow
from app.platform.identity.deps import get_current_user
from app.platform.identity.models import User

API_PREFIX = "/api/v1/production/schedule-anomalies"
ANOMALY_ID = "0f1e2d3c-4b5a-4968-8777-66554433aabb"


def _fake_record(**overrides: Any) -> ScheduleAnomalyRecord:
    defaults: dict[str, Any] = {
        "id": uuid.UUID(ANOMALY_ID),
        "product_code": "FA",
        "batch_no": "FA26314",
        "tank_no": "202A",
        "stage": "seed",
        "anomaly_type": "reseeded",
        "event_date": date(2026, 11, 28),
        "reason": "移种延后，原接种作废",
        "remark": None,
        "voided_at": None,
        "void_reason": None,
        "created_at": datetime.now(UTC),
        "updated_at": datetime.now(UTC),
    }
    defaults.update(overrides)
    return ScheduleAnomalyRecord(**defaults)


@pytest.fixture
async def auth_client(client: AsyncClient) -> AsyncIterator[AsyncClient]:
    async def _override_current_user() -> User:
        return User(
            id=uuid.uuid4(),
            name="异常接口测试用户",
            username=f"anomaly-api-{uuid.uuid4().hex[:10]}",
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
def no_real_db(monkeypatch: Any) -> None:
    """HTTP 层不触碰数据库：mock get_db 与服务层 DB 函数。"""
    service = anomaly_api.schedule_anomaly_service

    async def _override_get_db() -> AsyncIterator[AsyncSession]:
        yield AsyncMock(spec=AsyncSession)

    app.dependency_overrides[get_db] = _override_get_db
    monkeypatch.setattr(
        service,
        "list_anomalies",
        AsyncMock(
            return_value=([AnomalyRow(_fake_record(), "标记人", None)], 1), name="list"
        ),
    )
    monkeypatch.setattr(
        service,
        "create_anomaly",
        AsyncMock(return_value=_fake_record(), name="create"),
    )
    monkeypatch.setattr(
        service,
        "update_anomaly",
        AsyncMock(
            return_value=_fake_record(reason="等料延后", stage="ferment"), name="update"
        ),
    )
    monkeypatch.setattr(
        service,
        "void_anomaly",
        AsyncMock(
            return_value=_fake_record(
                voided_at=datetime(2026, 12, 7, 3, 0, tzinfo=UTC),
                void_reason="登记重复",
            ),
            name="void",
        ),
    )
    monkeypatch.setattr(
        service,
        "get_anomaly",
        AsyncMock(return_value=_fake_record(), name="get"),
    )
    monkeypatch.setattr(
        service,
        "load_anomaly_names",
        AsyncMock(
            return_value=AnomalyRow(_fake_record(), "标记人", "作废人"), name="names"
        ),
    )
    monkeypatch.setattr(
        service,
        "list_anomalies_for_export",
        AsyncMock(
            return_value=[AnomalyRow(_fake_record(), "标记人", None)], name="export"
        ),
    )
    monkeypatch.setattr(
        service,
        "build_anomalies_workbook",
        lambda rows: b"PKfake-xlsx",
    )
    try:
        yield
    finally:
        app.dependency_overrides.pop(get_db, None)


UPDATE_BODY = {
    "batch_no": None,
    "tank_no": "303A",
    "stage": "ferment",
    "anomaly_type": "delayed",
    "event_date": "2026-11-29",
    "reason": "等料延后",
    "remark": None,
}


@pytest.mark.anyio
async def test_list_returns_paginated_contract(
    auth_client: AsyncClient, no_real_db: None
) -> None:
    response = await auth_client.get(
        f"{API_PREFIX}?page=1&page_size=20&product=FA&anomaly_type=reseeded"
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["code"] == 200
    assert body["meta"]["total"] == 1
    item = body["data"][0]
    assert item["batch_no"] == "FA26314"
    assert item["anomaly_type_label"] == "补种"
    assert item["stage_label"] == "种子"
    assert item["created_by_name"] == "标记人"
    assert item["voided_at"] is None

    call = anomaly_api.schedule_anomaly_service.list_anomalies.await_args
    assert call.kwargs["anomaly_type"] == "reseeded"
    assert call.kwargs["page"] == 1
    assert call.kwargs["include_voided"] is False


@pytest.mark.anyio
async def test_list_passes_include_voided(
    auth_client: AsyncClient, no_real_db: None
) -> None:
    response = await auth_client.get(f"{API_PREFIX}?product=FA&include_voided=true")
    assert response.status_code == 200, response.text
    call = anomaly_api.schedule_anomaly_service.list_anomalies.await_args
    assert call.kwargs["include_voided"] is True


@pytest.mark.anyio
async def test_list_rejects_unknown_anomaly_type(
    auth_client: AsyncClient, no_real_db: None
) -> None:
    response = await auth_client.get(f"{API_PREFIX}?anomaly_type=unknown")
    assert response.status_code == 400


@pytest.mark.anyio
async def test_create_returns_serialized_record(
    auth_client: AsyncClient, no_real_db: None
) -> None:
    payload = {
        "product_code": "FA",
        "batch_no": "FA26314",
        "tank_no": "202A",
        "stage": "seed",
        "anomaly_type": "reseeded",
        "event_date": "2026-11-28",
        "reason": "移种延后，原接种作废",
    }
    response = await auth_client.post(API_PREFIX, json=payload)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["code"] == 200
    assert body["message"] == "异常已登记"
    assert body["data"]["anomaly_type_label"] == "补种"
    assert body["data"]["event_date"] == "2026-11-28"

    call = anomaly_api.schedule_anomaly_service.create_anomaly.await_args
    assert call.kwargs["batch_no"] == "FA26314"
    assert call.kwargs["stage"] == "seed"
    assert call.kwargs["created_by"] is not None


@pytest.mark.anyio
async def test_create_registers_by_date_without_batch(
    auth_client: AsyncClient, no_real_db: None
) -> None:
    """按日期登记：批号可以不填。"""
    response = await auth_client.post(
        API_PREFIX,
        json={
            "product_code": "FA",
            "tank_no": "202A",
            "stage": "seed",
            "anomaly_type": "contamination",
            "event_date": "2026-12-05",
            "reason": "种子镜检染菌，弃种",
        },
    )
    assert response.status_code == 200, response.text
    call = anomaly_api.schedule_anomaly_service.create_anomaly.await_args
    assert call.kwargs["batch_no"] is None
    assert call.kwargs["event_date"] == date(2026, 12, 5)


@pytest.mark.anyio
async def test_create_rejects_blank_reason(
    auth_client: AsyncClient, no_real_db: None
) -> None:
    """原因必填由服务层校验：空白原因映射为 400，而不是落库。"""
    from app.modules.production.schedule_anomaly_service import (
        AnomalyValidationError,
    )

    anomaly_api.schedule_anomaly_service.create_anomaly.side_effect = (
        AnomalyValidationError("原因不能为空")
    )
    response = await auth_client.post(
        API_PREFIX,
        json={
            "product_code": "FA",
            "anomaly_type": "other",
            "event_date": "2026-11-28",
            "reason": "",
        },
    )
    assert response.status_code == 400
    assert "原因不能为空" in response.json()["message"]


@pytest.mark.anyio
async def test_create_rejects_missing_required_fields(
    auth_client: AsyncClient, no_real_db: None
) -> None:
    response = await auth_client.post(
        API_PREFIX,
        json={"product_code": "FA"},
    )
    assert response.status_code == 422
    anomaly_api.schedule_anomaly_service.create_anomaly.assert_not_awaited()


@pytest.mark.anyio
async def test_create_rejects_product_outside_visible_scope(
    auth_client: AsyncClient, no_real_db: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """回归：只开放 FA 的用户不能给 MC 登记异常，后端直接 403。"""
    monkeypatch.setattr(
        anomaly_api,
        "current_page_visible_sections",
        SimpleNamespace(get=lambda: ["FA"]),
    )
    response = await auth_client.post(
        API_PREFIX,
        json={
            "product_code": "MC",
            "anomaly_type": "other",
            "event_date": "2026-11-28",
            "reason": "越权登记",
        },
    )
    assert response.status_code == 403
    anomaly_api.schedule_anomaly_service.create_anomaly.assert_not_awaited()


@pytest.mark.anyio
async def test_update_returns_updated_record(
    auth_client: AsyncClient, no_real_db: None
) -> None:
    response = await auth_client.patch(f"{API_PREFIX}/{ANOMALY_ID}", json=UPDATE_BODY)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["code"] == 200
    assert body["message"] == "异常已更新"
    assert body["data"]["reason"] == "等料延后"
    assert body["data"]["stage_label"] == "发酵"
    assert body["data"]["updated_by_name"] == "作废人"

    service = anomaly_api.schedule_anomaly_service
    get_call = service.get_anomaly.await_args
    assert get_call.args[1] == uuid.UUID(ANOMALY_ID)
    update_call = service.update_anomaly.await_args
    assert update_call.kwargs["stage"] == "ferment"
    assert update_call.kwargs["event_date"] == date(2026, 11, 29)
    assert update_call.kwargs["updated_by"] is not None


@pytest.mark.anyio
async def test_update_maps_validation_error_to_400(
    auth_client: AsyncClient, no_real_db: None
) -> None:
    from app.modules.production.schedule_anomaly_service import (
        AnomalyValidationError,
    )

    anomaly_api.schedule_anomaly_service.update_anomaly.side_effect = (
        AnomalyValidationError("不支持的阶段")
    )
    response = await auth_client.patch(f"{API_PREFIX}/{ANOMALY_ID}", json=UPDATE_BODY)
    assert response.status_code == 400
    assert "不支持的阶段" in response.json()["message"]


@pytest.mark.anyio
async def test_update_returns_409_for_voided_record(
    auth_client: AsyncClient, no_real_db: None
) -> None:
    from app.modules.production.schedule_anomaly_service import AnomalyStateError

    anomaly_api.schedule_anomaly_service.update_anomaly.side_effect = AnomalyStateError(
        "该异常已作废，不能修改"
    )
    response = await auth_client.patch(f"{API_PREFIX}/{ANOMALY_ID}", json=UPDATE_BODY)
    assert response.status_code == 409


@pytest.mark.anyio
async def test_update_returns_404_when_missing(
    auth_client: AsyncClient, no_real_db: None
) -> None:
    anomaly_api.schedule_anomaly_service.get_anomaly.return_value = None
    response = await auth_client.patch(f"{API_PREFIX}/{ANOMALY_ID}", json=UPDATE_BODY)
    assert response.status_code == 404
    anomaly_api.schedule_anomaly_service.update_anomaly.assert_not_awaited()


@pytest.mark.anyio
async def test_void_returns_voided_record(
    auth_client: AsyncClient, no_real_db: None
) -> None:
    response = await auth_client.post(
        f"{API_PREFIX}/{ANOMALY_ID}/void", json={"void_reason": "登记重复"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["code"] == 200
    assert body["message"] == "异常已作废"
    assert body["data"]["void_reason"] == "登记重复"
    assert body["data"]["voided_at"] == "2026-12-07T03:00:00+00:00"

    call = anomaly_api.schedule_anomaly_service.void_anomaly.await_args
    assert call.kwargs["void_reason"] == "登记重复"
    assert call.kwargs["updated_by"] is not None


@pytest.mark.anyio
async def test_void_requires_reason(auth_client: AsyncClient, no_real_db: None) -> None:
    response = await auth_client.post(f"{API_PREFIX}/{ANOMALY_ID}/void", json={})
    assert response.status_code == 422
    anomaly_api.schedule_anomaly_service.void_anomaly.assert_not_awaited()


@pytest.mark.anyio
async def test_void_returns_409_when_already_voided(
    auth_client: AsyncClient, no_real_db: None
) -> None:
    from app.modules.production.schedule_anomaly_service import AnomalyStateError

    anomaly_api.schedule_anomaly_service.void_anomaly.side_effect = AnomalyStateError(
        "该异常已作废"
    )
    response = await auth_client.post(
        f"{API_PREFIX}/{ANOMALY_ID}/void", json={"void_reason": "再次作废"}
    )
    assert response.status_code == 409


@pytest.mark.anyio
async def test_export_streams_xlsx_with_filters(
    auth_client: AsyncClient, no_real_db: None
) -> None:
    response = await auth_client.get(
        f"{API_PREFIX}/export?product=FA&anomaly_type=reseeded"
    )
    assert response.status_code == 200, response.text
    assert (
        response.headers["content-type"]
        == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    disposition = response.headers["content-disposition"]
    assert "schedule-anomalies" not in disposition
    call = anomaly_api.schedule_anomaly_service.list_anomalies_for_export.await_args
    assert call.kwargs["product_code"] == "FA"
    assert call.kwargs["anomaly_type"] == "reseeded"


@pytest.mark.anyio
async def test_create_passes_note_key_from_a_confirmed_note_draft(
    auth_client: AsyncClient, no_real_db: None
) -> None:
    """从待确认的减批备注登记时带上备注标识：服务层据此把该备注记为已确认。"""
    response = await auth_client.post(
        API_PREFIX,
        json={
            "product_code": "FA",
            "tank_no": "303A",
            "anomaly_type": "reduced",
            "event_date": "2025-12-05",
            "reason": "303A异常，5号减一批查罐",
            "note_key": "0f1e2d3c4b5a4968877766554433aabb",
        },
    )
    assert response.status_code == 200, response.text
    call = anomaly_api.schedule_anomaly_service.create_anomaly.await_args
    assert call.kwargs["note_key"] == "0f1e2d3c4b5a4968877766554433aabb"


@pytest.mark.anyio
async def test_create_without_note_key_keeps_it_empty(
    auth_client: AsyncClient, no_real_db: None
) -> None:
    """手工登记（不是从备注草稿来的）不带来源标识。"""
    response = await auth_client.post(
        API_PREFIX,
        json={
            "product_code": "FA",
            "anomaly_type": "reduced",
            "event_date": "2025-12-05",
            "reason": "罐体检查",
        },
    )
    assert response.status_code == 200, response.text
    call = anomaly_api.schedule_anomaly_service.create_anomaly.await_args
    assert call.kwargs["note_key"] is None
