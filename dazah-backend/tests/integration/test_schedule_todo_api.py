"""排产待处理事项端点集成测试。

真实路由 + mock 服务层 DB 调用：覆盖查询契约、忽略 / 恢复备注、标记 / 撤销
「不用处理」、入参校验 400/422、不存在 404、按产品可见范围 403 与操作人传递。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import date
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

import app.modules.production.schedule_todo_api as todo_api
from app.core.database import get_db
from app.main import app
from app.modules.production.schedule_todo_service import (
    TodoNotFoundError,
    TodoValidationError,
)
from app.platform.identity.deps import get_current_user
from app.platform.identity.models import User

API_PREFIX = "/api/v1/production/schedule-todos"
NOTE_KEY = "a" * 32
CHANGE_ID = "0f1e2d3c-4b5a-4968-8777-66554433aabb"


def _payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "product_code": "FA",
        "drafts": [
            {
                "note_key": NOTE_KEY,
                "text": "303A异常，5号减一批查罐",
                "event_date": "2025-12-05",
                "tank_no": "303A",
                "stage": None,
                "stage_label": None,
                "cut_count": 1,
                "status": "pending",
                "status_label": "待确认",
            }
        ],
        "changes": [
            {
                "id": CHANGE_ID,
                "event_date": "2026-12-05",
                "stage": "ferment",
                "stage_label": "进罐",
                "batch_no": "FA26314",
                "tank_no": "303A",
                "change_kind": "removed",
                "change_label": "减批",
                "new_tank_no": None,
                "old_at": "2026-12-05T21:00:00",
                "new_at": None,
                "repeat": 2,
                "recorded_at": "2026-12-08T01:30:00",
                "recorded_by_name": None,
                "source_label": "自动同步",
            }
        ],
        "missing": [
            {
                "event_date": "2026-12-06",
                "batch_no": "FA26315",
                "tank_no": "304A",
                "planned_time": "21:00",
            }
        ],
        "summary": {
            "draft_count": 1,
            "dismissed_draft_count": 0,
            "change_count": 2,
            "missing_count": 1,
        },
    }
    payload.update(overrides)
    return payload


@pytest.fixture
async def auth_client(client: AsyncClient) -> AsyncIterator[AsyncClient]:
    async def _override_current_user() -> User:
        return User(
            id=uuid.uuid4(),
            name="待处理接口测试用户",
            username=f"todo-api-{uuid.uuid4().hex[:10]}",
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
    service = todo_api.schedule_todo_service

    async def _override_get_db() -> AsyncIterator[AsyncSession]:
        yield AsyncMock(spec=AsyncSession)

    app.dependency_overrides[get_db] = _override_get_db
    monkeypatch.setattr(
        service, "build_todos", AsyncMock(return_value=_payload(), name="build")
    )
    monkeypatch.setattr(
        service, "dismiss_note", AsyncMock(return_value=None, name="dismiss_note")
    )
    monkeypatch.setattr(
        service, "restore_note", AsyncMock(return_value=None, name="restore_note")
    )
    monkeypatch.setattr(
        service,
        "dismiss_change",
        AsyncMock(return_value=None, name="dismiss_change"),
    )
    monkeypatch.setattr(
        service,
        "restore_change",
        AsyncMock(return_value=None, name="restore_change"),
    )
    try:
        yield
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.anyio
async def test_list_returns_the_todo_contract(
    auth_client: AsyncClient, no_real_db: None
) -> None:
    response = await auth_client.get(f"{API_PREFIX}?product=FA")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["code"] == 200
    data = body["data"]
    assert data["product_code"] == "FA"
    assert data["drafts"][0]["status_label"] == "待确认"
    assert data["drafts"][0]["event_date"] == "2025-12-05"
    assert data["changes"][0]["source_label"] == "自动同步"
    assert data["changes"][0]["repeat"] == 2
    assert data["missing"][0]["batch_no"] == "FA26315"
    assert data["summary"]["change_count"] == 2

    call = todo_api.schedule_todo_service.build_todos.await_args
    assert call.kwargs["product_code"] == "FA"
    # "今天"按北京时间算，决定哪些变动和进罐还在提示范围内
    assert isinstance(call.kwargs["today"], date)


@pytest.mark.anyio
async def test_list_rejects_product_outside_visible_scope(
    auth_client: AsyncClient, no_real_db: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """只开放 FA 的用户不能看 MC 的待处理事项。"""
    monkeypatch.setattr(
        todo_api,
        "current_page_visible_sections",
        SimpleNamespace(get=lambda: ["FA"]),
    )
    response = await auth_client.get(f"{API_PREFIX}?product=MC")
    assert response.status_code == 403
    todo_api.schedule_todo_service.build_todos.assert_not_awaited()


@pytest.mark.anyio
async def test_dismiss_note_passes_key_text_and_operator(
    auth_client: AsyncClient, no_real_db: None
) -> None:
    response = await auth_client.post(
        f"{API_PREFIX}/notes/dismiss",
        json={
            "product_code": "FA",
            "note_key": NOTE_KEY,
            "text": "303A异常，5号减一批查罐",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["message"] == "已忽略该备注"

    call = todo_api.schedule_todo_service.dismiss_note.await_args
    assert call.kwargs["product_code"] == "FA"
    assert call.kwargs["key"] == NOTE_KEY
    assert call.kwargs["text"] == "303A异常，5号减一批查罐"
    assert call.kwargs["user_id"] is not None


@pytest.mark.anyio
async def test_dismiss_note_rejects_blank_fields_and_bad_payload(
    auth_client: AsyncClient, no_real_db: None
) -> None:
    """标识 / 原文为空是业务 400（服务层校验）；缺字段是 422，都不落库。"""
    todo_api.schedule_todo_service.dismiss_note.side_effect = TodoValidationError(
        "缺少备注标识"
    )
    response = await auth_client.post(
        f"{API_PREFIX}/notes/dismiss",
        json={"product_code": "FA", "note_key": " ", "text": "备注"},
    )
    assert response.status_code == 400
    assert "缺少备注标识" in response.json()["message"]

    todo_api.schedule_todo_service.dismiss_note.reset_mock()
    response = await auth_client.post(
        f"{API_PREFIX}/notes/dismiss", json={"product_code": "FA"}
    )
    assert response.status_code == 422
    todo_api.schedule_todo_service.dismiss_note.assert_not_awaited()


@pytest.mark.anyio
async def test_dismiss_note_rejects_product_outside_visible_scope(
    auth_client: AsyncClient, no_real_db: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        todo_api,
        "current_page_visible_sections",
        SimpleNamespace(get=lambda: ["FA"]),
    )
    response = await auth_client.post(
        f"{API_PREFIX}/notes/dismiss",
        json={"product_code": "DR", "note_key": NOTE_KEY, "text": "备注"},
    )
    assert response.status_code == 403
    todo_api.schedule_todo_service.dismiss_note.assert_not_awaited()


@pytest.mark.anyio
async def test_restore_note_and_its_404(
    auth_client: AsyncClient, no_real_db: None
) -> None:
    response = await auth_client.post(
        f"{API_PREFIX}/notes/{NOTE_KEY}/restore?product=FA"
    )
    assert response.status_code == 200, response.text
    assert response.json()["message"] == "已恢复该备注"
    call = todo_api.schedule_todo_service.restore_note.await_args
    assert call.kwargs == {"product_code": "FA", "key": NOTE_KEY}

    todo_api.schedule_todo_service.restore_note.side_effect = TodoNotFoundError(
        "该备注没有被忽略"
    )
    response = await auth_client.post(
        f"{API_PREFIX}/notes/{NOTE_KEY}/restore?product=FA"
    )
    assert response.status_code == 404


@pytest.mark.anyio
async def test_dismiss_change_passes_id_product_and_operator(
    auth_client: AsyncClient, no_real_db: None
) -> None:
    response = await auth_client.post(
        f"{API_PREFIX}/changes/{CHANGE_ID}/dismiss?product=FA"
    )
    assert response.status_code == 200, response.text
    assert response.json()["message"] == "已标记为不用处理"

    call = todo_api.schedule_todo_service.dismiss_change.await_args
    assert call.kwargs["product_code"] == "FA"
    assert call.kwargs["change_id"] == uuid.UUID(CHANGE_ID)
    assert call.kwargs["user_id"] is not None


@pytest.mark.anyio
async def test_dismiss_change_maps_not_found_and_scope(
    auth_client: AsyncClient, no_real_db: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    todo_api.schedule_todo_service.dismiss_change.side_effect = TodoNotFoundError(
        "该排产变动不存在"
    )
    response = await auth_client.post(
        f"{API_PREFIX}/changes/{CHANGE_ID}/dismiss?product=FA"
    )
    assert response.status_code == 404

    todo_api.schedule_todo_service.dismiss_change.reset_mock()
    monkeypatch.setattr(
        todo_api,
        "current_page_visible_sections",
        SimpleNamespace(get=lambda: ["MC"]),
    )
    response = await auth_client.post(
        f"{API_PREFIX}/changes/{CHANGE_ID}/dismiss?product=FA"
    )
    assert response.status_code == 403
    todo_api.schedule_todo_service.dismiss_change.assert_not_awaited()


@pytest.mark.anyio
async def test_restore_change_maps_404_and_400(
    auth_client: AsyncClient, no_real_db: None
) -> None:
    response = await auth_client.post(
        f"{API_PREFIX}/changes/{CHANGE_ID}/restore?product=FA"
    )
    assert response.status_code == 200, response.text
    assert response.json()["message"] == "已撤销标记"

    service = todo_api.schedule_todo_service
    service.restore_change.side_effect = TodoNotFoundError("该排产变动不存在")
    response = await auth_client.post(
        f"{API_PREFIX}/changes/{CHANGE_ID}/restore?product=FA"
    )
    assert response.status_code == 404

    # 没标记过的变动不能撤销：业务 400
    service.restore_change.side_effect = TodoValidationError(
        "该排产变动没有被标记为不用处理"
    )
    response = await auth_client.post(
        f"{API_PREFIX}/changes/{CHANGE_ID}/restore?product=FA"
    )
    assert response.status_code == 400


@pytest.mark.anyio
async def test_change_id_must_be_a_uuid(
    auth_client: AsyncClient, no_real_db: None
) -> None:
    response = await auth_client.post(
        f"{API_PREFIX}/changes/not-a-uuid/dismiss?product=FA"
    )
    assert response.status_code == 422
    todo_api.schedule_todo_service.dismiss_change.assert_not_awaited()
