"""检验飞书通用 CRUD 路由的 AsyncClient 集成测试（真实路由栈）。

覆盖：非法实体 400、未配置飞书全路由 4xx+中文消息、只读权限 403、
mock BitableClient 成功路径（断言审计调用）、附件代理下载多策略。
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from httpx import AsyncClient, ReadTimeout
from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.main import app
from app.modules.quality.service import feishu_record_writing
from app.platform.audit.models import AuditLog
from app.platform.identity.deps import get_current_user


class _FakeEntity:
    app_token = "app_token_1"
    table_id = "tbl_insp"
    enable_push_to_feishu = True
    enable_pull_from_feishu = True
    field_mappings = {}


class _FakeRuntime:
    app_id = "cli_1"
    app_secret = "secret_1"
    is_enabled = lambda self: True  # noqa: E731


class _FakeBitable:
    def __init__(self, *args, **kwargs) -> None:
        self.created = []

    async def list_fields(self, table_id: str) -> list[dict]:
        return [
            {"field_name": "批号", "ui_type": "Text"},
            {"field_name": "含量", "ui_type": "Number"},
        ]

    async def create_record(
        self,
        table_id: str,
        fields: dict,
        *,
        user_id_type: str = "open_id",
        retry: bool = True,
        client_token: str | None = None,
    ) -> dict:
        self.created.append(fields)
        return {"record_id": "rec_new"}

    async def update_record(
        self,
        table_id: str,
        record_id: str,
        fields: dict,
        *,
        user_id_type: str = "open_id",
        retry: bool = True,
    ) -> dict:
        return {"record_id": record_id}

    async def delete_record(self, table_id: str, record_id: str) -> dict:
        return {}

    async def get_record(self, table_id: str, record_id: str) -> dict | None:
        return {
            "record_id": record_id,
            "fields": {"批号": "B-1", "含量": 99.5},
        }


def _patch_feishu_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """让未配置飞书的场景返回明确 400（默认 dev 环境未启用）。"""
    import app.modules.quality.service.inspection_feishu_crud as svc
    from app.core.exceptions import AppException

    async def _raise(db, entity_code: str, *, direction: str):
        raise AppException(
            message=f"{entity_code} 飞书 Base 未启用", status_code=400
        )

    monkeypatch.setattr(svc, "_resolve_runtime_entity", _raise)


def _patch_feishu_success(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.modules.quality.service.inspection_feishu_crud as svc
    from app.platform.integrations.feishu.auth import FeishuAuth

    async def _resolve(db, entity_code: str, *, direction: str):
        return _FakeRuntime(), _FakeEntity()

    monkeypatch.setattr(svc, "_resolve_runtime_entity", _resolve)
    monkeypatch.setattr(svc, "BitableClient", _FakeBitable)
    monkeypatch.setattr(
        FeishuAuth, "get_tenant_access_token", AsyncMock(return_value="token-x")
    )


# ─── 非法实体 / 未配置飞书 4xx ────────────────────────────────────


@pytest.mark.anyio
async def test_unknown_entity_returns_400(client: AsyncClient) -> None:
    resp = await client.post(
        "/api/v1/quality/inspection/feishu/not_real/records",
        json={"fields": {"批号": "B-1"}},
    )
    assert resp.status_code == 400
    body = resp.json()
    assert "不支持的飞书实体" in body.get("message", "")


@pytest.mark.anyio
async def test_attachment_preview_inline_pdf(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """附件预览端点：mock 服务层返回 PDF，断言 inline 响应头与内容。"""
    import app.modules.quality.api.inspection_feishu_crud as crud_api

    async def _fake_preview(db, entity_code, record_id, file_token):
        assert entity_code == "qc_items_inventory"
        assert record_id == "rec_1"
        assert file_token == "ft"
        return b"%PDF-1.4 test", "application/pdf", "报告单.pdf"

    monkeypatch.setattr(
        crud_api, "get_inspection_feishu_attachment_preview", _fake_preview
    )
    resp = await client.get(
        "/api/v1/quality/inspection/feishu/qc_items_inventory/records/rec_1/attachments/ft/preview"
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/pdf")
    disposition = resp.headers["content-disposition"]
    assert disposition.startswith("inline")
    assert "%E6%8A%A5%E5%91%8A%E5%8D%95.pdf" in disposition


@pytest.mark.anyio
async def test_attachment_preview_unconfigured_returns_400(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_feishu_enabled(monkeypatch)
    resp = await client.get(
        "/api/v1/quality/inspection/feishu/qc_items_inventory/records/rec_1/attachments/ft/preview"
    )
    assert resp.status_code == 400
    assert "飞书 Base 未启用" in resp.json().get("message", "")


@pytest.mark.anyio
async def test_unconfigured_feishu_returns_400_with_message(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_feishu_enabled(monkeypatch)
    checks = [
        ("GET", "/api/v1/quality/inspection/feishu/qc_items_inventory/fields", None),
        (
            "POST",
            "/api/v1/quality/inspection/feishu/qc_items_inventory/records",
            {"fields": {"批号": "B-1"}},
        ),
        (
            "PUT",
            "/api/v1/quality/inspection/feishu/qc_items_inventory/records/rec_1",
            {"fields": {"批号": "B-2"}},
        ),
        (
            "DELETE",
            "/api/v1/quality/inspection/feishu/qc_items_inventory/records/rec_1",
            None,
        ),
        (
            "GET",
            "/api/v1/quality/inspection/feishu/qc_items_inventory/records/rec_1/attachments/ft/content",
            None,
        ),
    ]
    for method, url, payload in checks:
        resp = await client.request(method, url, json=payload)
        assert resp.status_code == 400, f"{method} {url} -> {resp.status_code}"
        assert "飞书 Base 未启用" in resp.json().get("message", "")

    # pull 端点未配置时优雅降级（200 + 0），不报错
    pull = await client.post(
        "/api/v1/quality/inspection/feishu/qc_items_inventory/pull"
    )
    assert pull.status_code == 200
    assert pull.json()["data"] == {"synced": 0, "failed": 0}


# ─── 只读权限 403 ──────────────────────────────────────────────────


@pytest.mark.anyio
async def test_readonly_permission_forbidden_on_write(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.main import app
    from app.modules.quality.api import deps as quality_deps
    from app.platform.identity.deps import get_current_user
    from app.platform.identity.models import User
    from app.platform.identity.page_permissions import PagePermissionService
    from app.platform.identity.page_policy import api_binding_for_route
    from app.platform.identity.schemas import EffectivePageGrantOut, PageDataScopeInput

    async def _readonly(db, user_id):
        return ["quality:read"]

    _patch_feishu_success(monkeypatch)
    monkeypatch.setattr(quality_deps, "resolve_user_permissions", _readonly)
    user = User(id=uuid4(), name="只读质量用户", role="user", status="active")
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: user)
    binding = api_binding_for_route(
        "PUT", "/api/v1/quality/inspection/feishu/{entity_code}/records/{record_id}"
    )
    assert binding is not None
    grants = [
        EffectivePageGrantOut(
            page_key=page_key,
            module_code="quality",
            permissions=["access", "query"],
            data_scope=PageDataScopeInput(scope_type="all"),
            source="user",
        )
        for page_key in binding.page_keys
    ]
    monkeypatch.setattr(
        PagePermissionService, "effective_grants", AsyncMock(return_value=grants)
    )
    update = AsyncMock()
    delete = AsyncMock()
    monkeypatch.setattr(_FakeBitable, "update_record", update)
    monkeypatch.setattr(_FakeBitable, "delete_record", delete)

    for method, url in [
        ("PUT", "/api/v1/quality/inspection/feishu/qc_items_inventory/records/rec_1"),
        (
            "DELETE",
            "/api/v1/quality/inspection/feishu/qc_items_inventory/records/rec_1",
        ),
    ]:
        resp = await client.request(method, url, json={"fields": {"批号": "B-2"}})
        assert resp.status_code == 403, f"{method} -> {resp.status_code}"
    update.assert_not_awaited()
    delete.assert_not_awaited()


# ─── 成功路径（mock Bitable + 审计断言） ──────────────────────────


@pytest.mark.anyio
async def test_maintenance_completion_uses_the_push_configuration(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, mirror_session_factory
) -> None:
    from app.modules.quality.api import inspection_feishu_crud as api
    from app.modules.quality.service import maintenance_schedule, quality_feishu_pages
    from app.platform.integrations.feishu import bitable

    done = maintenance_schedule._to_ms(date(2026, 9, 16))
    fields = {
        "设备编号": "QC-TEST",
        "维护内容": "清洗",
        "是否完成": "否",
        "维护日期": done,
    }
    record = {"record_id": "rec-maint", "fields": fields}
    resolve = AsyncMock(return_value=(_FakeRuntime(), _FakeEntity()))
    remote = SimpleNamespace(
        app_token="test-base",
        get_record=AsyncMock(return_value=record),
        search_records_page=AsyncMock(
            return_value={"items": [record], "total": 1, "has_more": False}
        ),
        update_record=AsyncMock(return_value={"record_id": "rec-maint"}),
        create_record=AsyncMock(return_value={"record_id": "rec-next"}),
    )
    monkeypatch.setattr(quality_feishu_pages, "_resolve_runtime_entity", resolve)
    monkeypatch.setattr(bitable, "BitableClient", lambda **_: remote)
    monkeypatch.setattr(api, "async_session_factory", mirror_session_factory)
    monkeypatch.setattr(
        api, "update_inspection_feishu_record", AsyncMock(return_value=record)
    )
    monkeypatch.setattr(api, "_maybe_refresh_entity_mirror", AsyncMock())
    write_through = AsyncMock()
    monkeypatch.setattr(api, "_sync_single_record_to_mirror", write_through)
    monkeypatch.setattr(
        maintenance_schedule,
        "_load_page",
        AsyncMock(
            return_value={
                "items": [{"仪器编号": "QC-TEST", "维护内容": "清洗", "周期（月）": 3}]
            }
        ),
    )

    response = await client.put(
        "/api/v1/quality/inspection/feishu/qc_instr_maintenance/records/rec-maint",
        json={"fields": {"维护日期": done}},
    )
    assert response.status_code == 200
    assert resolve.await_args.kwargs["direction"] == "push"
    remote.create_record.assert_awaited_once()
    assert remote.create_record.await_args.kwargs["retry"] is False
    assert remote.create_record.await_args.args[1]["下次维保时间"] == (
        maintenance_schedule._to_ms(date(2026, 12, 16))
    )
    write_through.assert_awaited_once_with("qc_instr_maintenance", "rec-next")


@pytest.mark.anyio
async def test_create_record_success_and_audit(
    client: AsyncClient,
    db_session: AsyncSession,
    mirror_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_feishu_success(monkeypatch)
    actor = await app.dependency_overrides[get_current_user]()
    actor_id = actor.id
    actor.username = f"inspection-write-{actor_id.hex}"
    db_session.add(actor)
    await db_session.commit()
    audit_query = select(AuditLog).where(AuditLog.user_id == actor_id)
    observed_attempts = []

    async def create_remote(*args, retry, **kwargs):
        async with mirror_session_factory() as observer:
            requested = (await observer.scalars(audit_query)).one()
            observed_attempts.append((requested.action, str(requested.id), retry))
        return {"record_id": "rec_new"}

    monkeypatch.setattr(_FakeBitable, "create_record", create_remote)
    try:
        resp = await client.post(
            "/api/v1/quality/inspection/feishu/qc_items_inventory/records",
            json={"fields": {"批号": "B-1", "含量": 99.5}},
        )
        assert resp.status_code == 200
        assert resp.json()["data"]["record_id"] == "rec_new"
        [(action, attempt_id, retry)] = observed_attempts
        assert action == "feishu_record_write_requested"
        assert retry is False
        async with mirror_session_factory() as observer:
            results = await observer.scalars(
                audit_query.where(AuditLog.action == "feishu_record_created")
            )
            result = results.one()
            assert result.resource_type == "quality.feishu.qc_items_inventory"
            assert result.extra["feishu_record_id"] == "rec_new"
            assert result.extra["attempt_id"] == attempt_id
    finally:
        await db_session.execute(delete(AuditLog).where(AuditLog.user_id == actor_id))
        await db_session.delete(actor)
        await db_session.commit()


@pytest.mark.anyio
@pytest.mark.parametrize("missing_receipt", [True, False])
async def test_inspection_create_without_receipt_does_not_publish_a_success(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, missing_receipt: bool
) -> None:
    from app.modules.quality.api import inspection_feishu_crud as api
    from app.modules.quality.service import inspection_feishu_crud as svc

    _patch_feishu_success(monkeypatch)
    create = AsyncMock(
        return_value={},
        side_effect=None
        if missing_receipt
        else ReadTimeout("synthetic private diagnostic"),
    )
    attempt_id = uuid4()
    audit = AsyncMock(return_value=SimpleNamespace(id=attempt_id))
    warehouse = AsyncMock()
    mirror = AsyncMock()
    monkeypatch.setattr(_FakeBitable, "create_record", create)
    monkeypatch.setattr(feishu_record_writing, "record_audit_log", audit)
    monkeypatch.setattr(svc, "maybe_sync_result_to_warehouse", warehouse)
    monkeypatch.setattr(api, "_maybe_refresh_entity_mirror", mirror)

    response = await client.post(
        "/api/v1/quality/inspection/feishu/qc_items_inventory/records",
        json={"fields": {"批号": "B-WITHOUT-RECEIPT"}},
    )
    assert response.status_code == 502
    assert "synthetic private diagnostic" not in response.text
    create.assert_awaited_once()
    assert create.call_args.kwargs["retry"] is False
    assert [call.kwargs["action"] for call in audit.await_args_list] == [
        "feishu_record_write_requested",
        "feishu_record_write_result",
    ]
    assert audit.call_args.kwargs["extra"]["status"] == "unknown"
    assert audit.call_args.kwargs["extra"]["attempt_id"] == str(attempt_id)
    warehouse.assert_not_awaited()
    mirror.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("audit_stage", ["request", "result"])
async def test_inspection_audit_failure_preserves_known_write_outcome(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, audit_stage: str
) -> None:
    from app.modules.quality.api import inspection_feishu_crud as api

    _patch_feishu_success(monkeypatch)
    create = AsyncMock(return_value={"record_id": "rec-confirmed"})
    audit_error = SQLAlchemyError("synthetic private diagnostic")
    audit = AsyncMock(
        side_effect=[audit_error]
        if audit_stage == "request"
        else [SimpleNamespace(id=uuid4()), audit_error]
    )
    mirror = AsyncMock()
    monkeypatch.setattr(_FakeBitable, "create_record", create)
    monkeypatch.setattr(feishu_record_writing, "record_audit_log", audit)
    monkeypatch.setattr(api, "_maybe_refresh_entity_mirror", mirror)

    response = await client.post(
        "/api/v1/quality/inspection/feishu/qc_items_inventory/records",
        json={"fields": {"批号": "B-AUDIT-FAILURE"}},
    )
    assert "synthetic private diagnostic" not in response.text
    if audit_stage == "request":
        assert response.status_code == 503
        create.assert_not_awaited()
        mirror.assert_not_awaited()
    else:
        assert response.status_code == 200
        assert response.json()["data"]["record_id"] == "rec-confirmed"
        create.assert_awaited_once()
        mirror.assert_awaited_once()


@pytest.mark.anyio
async def test_inspection_update_rejects_receipt_for_a_different_record(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.quality.api import inspection_feishu_crud as api
    from app.modules.quality.service import inspection_feishu_crud as svc

    _patch_feishu_success(monkeypatch)
    update = AsyncMock(return_value={"record_id": "rec-other"})
    audit = AsyncMock(return_value=SimpleNamespace(id=uuid4()))
    warehouse = AsyncMock()
    mirror = AsyncMock()
    monkeypatch.setattr(_FakeBitable, "update_record", update)
    monkeypatch.setattr(feishu_record_writing, "record_audit_log", audit)
    monkeypatch.setattr(svc, "maybe_sync_result_to_warehouse", warehouse)
    monkeypatch.setattr(api, "_maybe_refresh_entity_mirror", mirror)

    response = await client.put(
        "/api/v1/quality/inspection/feishu/qc_items_inventory/records/rec-target",
        json={"fields": {"批号": "B-WRONG-RECEIPT"}},
    )

    assert response.status_code == 502
    update.assert_awaited_once()
    assert update.call_args.args[1] == "rec-target"
    assert update.call_args.kwargs["retry"] is False
    assert audit.call_args.kwargs["action"] == "feishu_record_write_result"
    assert audit.call_args.kwargs["extra"]["feishu_record_id"] == "rec-target"
    assert audit.call_args.kwargs["extra"]["status"] == "unknown"
    warehouse.assert_not_awaited()
    mirror.assert_not_awaited()
