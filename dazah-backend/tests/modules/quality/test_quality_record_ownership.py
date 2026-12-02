"""Verify the parent relationship used to authorize quality records."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db
from app.core.exceptions import AppException, ForbiddenException, NotFoundException
from app.main import app_exception_handler
from app.modules.agent.schemas import (
    AgentToolExecuteRequest,
    AgentToolExecuteResponse,
    AgentTrustedSubject,
)
from app.modules.agent.tool_registration import ensure_agent_tools_registered
from app.modules.agent.tools import ToolExecutor
from app.modules.quality import repository
from app.modules.quality.api import router as quality_router
from app.modules.quality.models import (
    CAPA,
    AttachmentReview,
    CapaPlanTrack,
    ChangeActionPlan,
    ChangeControl,
    Deviation,
)
from app.modules.quality.service import change_action_plan, feishu_capa
from app.modules.quality.service.quality_notification_settings import (
    ChangeActionPlanDueConfig,
)
from app.platform.identity.deps import get_current_user, require_module_view
from app.platform.identity.models import Department, User
from app.platform.identity.page_permission_repository import PagePermissionRepository
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.schemas import EffectivePageGrantOut, PageDataScopeInput


def _reviewer(name: str, suffix: str, department: str) -> User:
    return User(
        username=f"{name}-{suffix}",
        name=name,
        role="user",
        status="active",
        auth_source="local",
        department=department,
    )


@pytest.mark.anyio
async def test_native_capa_plans_use_local_ownership_in_http_and_agent(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    suffix = uuid4().hex[:12]
    allowed = Department(name=f"质量-{suffix}", feishu_department_id=f"dep-{suffix}")
    actor = _reviewer("Reviewer", suffix, allowed.name)
    other = f"外部-{suffix}"
    own = CAPA(capa_code=f"CA-{suffix}", title="本部", department=allowed.name)
    outside = CAPA(capa_code=f"CB-{suffix}", title="外部", department=other)
    removed = CAPA(
        capa_code=f"CD-{suffix}", title="已删", department=allowed.name, is_deleted=True
    )
    db_session.add_all([allowed, actor, own, outside, removed])
    await db_session.flush()

    table_id = f"table-{suffix}"
    records = {
        key: {
            "record_id": f"{key}-{suffix}",
            "fields": {"CAPA编号": own.capa_code, "计划内容": key},
            "last_modified_time": len(key),
        }
        for key in (
            "own",
            "legacy",
            "other",
            "deleted",
            "parent-deleted",
            "foreign",
            "unlinked",
        )
    }
    bindings = [
        ("own", own, table_id),
        ("legacy", own, None),
        ("other", outside, table_id),
        ("deleted", own, table_id),
        ("parent-deleted", removed, table_id),
        ("foreign", own, "previous-table"),
    ]
    db_session.add_all(
        CapaPlanTrack(
            capa_id=parent.id,
            capa_code=parent.capa_code,
            plan_content=key,
            department=allowed.name,
            is_deleted=key == "deleted",
            feishu_base_record_id=str(records[key]["record_id"]),
            feishu_base_table_id=bound_table,
        )
        for key, parent, bound_table in bindings
    )
    await db_session.flush()
    remote = SimpleNamespace(
        search_records=AsyncMock(return_value=list(records.values())),
        get_record=AsyncMock(return_value=records["own"]),
    )
    monkeypatch.setattr(feishu_capa, "_make_client", lambda *_: remote)
    monkeypatch.setattr(
        feishu_capa,
        "_resolve_entity",
        AsyncMock(return_value=(object(), SimpleNamespace(table_id=table_id))),
    )
    page_key = "quality:capas:capa-plans"
    grant = EffectivePageGrantOut(
        page_key=page_key,
        module_code="quality",
        permissions=["access", "query", "operate"],
        sensitive_actions=["delete"],
        data_scope=PageDataScopeInput(
            scope_type="departments", department_ids=[allowed.feishu_department_id]
        ),
        source="user",
    )
    monkeypatch.setattr(
        PagePermissionRepository,
        "get_rollout",
        AsyncMock(return_value=SimpleNamespace(status="enforced")),
    )
    grants = AsyncMock(return_value=[grant])
    monkeypatch.setattr(PagePermissionService, "effective_grants", grants)
    app = FastAPI()
    app.add_exception_handler(AppException, app_exception_handler)
    app.include_router(
        quality_router,
        prefix="/api/v1/quality",
        dependencies=[Depends(require_module_view("quality"))],
    )
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_settings] = lambda: SimpleNamespace(
        effective_module_access_mode="all"
    )
    app.dependency_overrides[get_current_user] = lambda: actor
    base = "/api/v1/quality/feishu/capa-plan-tracks"
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-Dazah-Page-Key": page_key},
    ) as client:
        listed = await client.get(base)
        assert listed.status_code == 200, listed.text
        assert {row["record_id"] for row in listed.json()["data"]} == {
            records["own"]["record_id"],
            records["legacy"]["record_id"],
        }
        first_page = await client.get(base, params={"page_size": 1})
        assert (
            first_page.json()["data"][0]["record_id"] == records["legacy"]["record_id"]
        )
        for denied in ("other", "deleted", "parent-deleted", "foreign", "unlinked"):
            detail = await client.get(f"{base}/{records[denied]['record_id']}")
            assert detail.status_code == 403, detail.text
        remote.get_record.assert_not_awaited()
        own_record_path = f"{base}/{records['own']['record_id']}"
        assert (await client.get(own_record_path)).status_code == 200
        assert (await client.post(base, json={})).status_code == 405
        assert (await client.put(own_record_path, json={})).status_code == 405
        assert (await client.delete(own_record_path)).status_code == 405

        grants.return_value = [
            grant.model_copy(
                update={"data_scope": PageDataScopeInput(scope_type="all")}
            )
        ]
        all_departments = await client.get(base)
        assert all_departments.status_code == 200, all_departments.text
        assert {row["record_id"] for row in all_departments.json()["data"]} == {
            records[key]["record_id"] for key in ("own", "legacy", "other", "unlinked")
        }

    ensure_agent_tools_registered()
    executor = ToolExecutor()
    monkeypatch.setattr(
        executor, "_resolve_tool_page_grant", AsyncMock(return_value=grant)
    )

    async def invoke(
        operation: str, params: dict[str, str]
    ) -> AgentToolExecuteResponse:
        spec = executor.registry.require(operation)
        request = AgentToolExecuteRequest(
            operation=operation,
            params=params,
            subject=AgentTrustedSubject(
                tenant_id="demo", user_id=actor.id, source="web"
            ),
        )
        return await executor._invoke_tool(
            db_session,
            spec=spec,
            request=request,
            validated=spec.input_model.model_validate(request.params),
            session_id=None,
            user_id=actor.id,
            user=actor,
            agent_service=None,
        )

    result = await invoke("quality.list_feishu_capa_plan_tracks", {})
    assert result.data["total"] == 2
    with pytest.raises(ForbiddenException):
        await invoke(
            "quality.get_feishu_capa_plan_track",
            {"record_id": str(records["other"]["record_id"])},
        )
    assert remote.get_record.await_count == 1


@pytest.mark.anyio
async def test_attachment_review_uses_each_parent_and_reviewer_for_standalone_rows(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    suffix = uuid4().hex[:12]
    department_id = f"quality-{suffix}"
    own = Department(name=f"质量-{suffix}", feishu_department_id=department_id)
    actor = _reviewer("Reviewer", suffix, own.name)
    outsider = _reviewer("Other", suffix, f"外部-{suffix}")
    deviation = Deviation(
        deviation_code=f"DEV-{suffix}", title="本部偏差", department=own.name
    )
    deleted = Deviation(
        deviation_code=f"DELETED-{suffix}",
        title="已删除偏差",
        department=own.name,
        is_deleted=True,
    )
    capa = CAPA(
        capa_code=f"CAPA-{suffix}", title="外部措施", department=outsider.department
    )
    same_department_capa = CAPA(
        capa_code=f"OWN-CAPA-{suffix}", title="本部措施", department=own.name
    )
    db_session.add_all(
        [own, actor, outsider, deviation, deleted, capa, same_department_capa]
    )
    await db_session.flush()
    url = f"https://example.test/{suffix}"

    def review(*, reviewer=actor, **parents):
        return AttachmentReview(
            reviewer_id=reviewer.id, attachment_url=url, content="审核意见", **parents
        )

    own_row = review(deviation_id=deviation.id, reviewer=outsider)
    own_standalone = review()
    hidden = [
        review(capa_id=capa.id),
        review(deviation_id=deviation.id, capa_id=capa.id),
        review(deviation_id=deleted.id),
        review(reviewer=outsider),
        review(capa_id=same_department_capa.id),
    ]
    db_session.add_all([own_row, own_standalone, *hidden])
    await db_session.flush()

    page_key = "quality:validation:validation-ai-review"
    grant = EffectivePageGrantOut(
        page_key=page_key,
        module_code="quality",
        permissions=["access", "query", "operate"],
        sensitive_actions=["delete"],
        data_scope=PageDataScopeInput(scope_type="not_applicable"),
        source="user",
    )
    department_scope = PageDataScopeInput(
        scope_type="departments", department_ids=[department_id]
    )
    parent_grant = EffectivePageGrantOut(
        page_key="quality:deviations:deviation-ledger",
        module_code="quality",
        permissions=["access", "query"],
        sensitive_actions=[],
        data_scope=department_scope,
        source="user",
    )
    grants = [grant, parent_grant]
    monkeypatch.setattr(
        PagePermissionRepository,
        "get_rollout",
        AsyncMock(return_value=SimpleNamespace(status="enforced")),
    )
    monkeypatch.setattr(
        PagePermissionService, "effective_grants", AsyncMock(return_value=grants)
    )
    app = FastAPI()
    app.add_exception_handler(AppException, app_exception_handler)
    app.include_router(
        quality_router,
        prefix="/api/v1/quality",
        dependencies=[Depends(require_module_view("quality"))],
    )
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_settings] = lambda: SimpleNamespace(
        effective_module_access_mode="all"
    )
    app.dependency_overrides[get_current_user] = lambda: actor
    base = "/api/v1/quality/attachment-reviews"
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-Dazah-Page-Key": page_key},
    ) as client:
        result = await client.get(base, params={"attachment_url": url})
        assert result.status_code == 200, result.text
        visible = {row["id"] for row in result.json()["data"]}
        assert visible == {str(own_row.id), str(own_standalone.id)}

        payload = {
            "deviation_id": str(deviation.id),
            "capa_id": str(capa.id),
            "attachment_url": url,
            "content": "需要同时检查两个父记录",
        }
        denied = await client.post(base, json=payload)
        assert denied.status_code == 403, denied.text
        for row in hidden:
            absent = await client.delete(f"{base}/{row.id}")
            assert absent.status_code == 404, absent.text
            assert not row.is_deleted
        created = await client.post(base, json={**payload, "capa_id": None})
        assert created.status_code == 200, created.text
        assert created.json()["data"]["reviewer_id"] == str(actor.id)
        for _ in range(2):
            result = await client.delete(f"{base}/{own_row.id}")
            assert result.status_code == 200, result.text
        assert own_row.is_deleted
        grants.append(
            parent_grant.model_copy(update={"page_key": "quality:capas:capa-ledger"})
        )
        created = await client.post(
            base, json={**payload, "capa_id": str(same_department_capa.id)}
        )
        assert created.status_code == 200, created.text


@pytest.mark.anyio
async def test_registered_plan_tools_use_the_same_parent_for_reads_and_writes(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = await db_session.connection()
    async with AsyncSession(
        bind=connection,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    ) as db:
        suffix = uuid4().hex[:12]
        department_id = f"quality-{suffix}"
        own = Department(name=f"质量-{suffix}", feishu_department_id=department_id)
        actor = _reviewer("Planner", suffix, own.name)
        own_change = ChangeControl(
            change_code=f"BG-own-{suffix}", applicant_department=own.name
        )
        hidden_change = ChangeControl(
            change_code=f"BG-hidden-{suffix}", applicant_department=f"外部-{suffix}"
        )
        db.add_all([own, actor, own_change, hidden_change])
        await db.flush()
        today = datetime.now(UTC).date()

        def plan(label, change_code, **kwargs):
            return ChangeActionPlan(
                project_name=label,
                change_code=change_code,
                deadline_date=today - timedelta(days=1),
                **kwargs,
            )

        renamed = plan(
            "改号后的计划",
            f"BG-old-{suffix}",
            change_id=own_change.id,
            feishu_record_id=f"rec-{suffix}",
            sync_status="synced",
        )
        legacy = plan("仅按编号关联", own_change.change_code)
        conflict = plan("冲突关联", own_change.change_code, change_id=hidden_change.id)
        hidden = plan("外部计划", hidden_change.change_code, change_id=hidden_change.id)
        standalone = plan("独立计划", f"BG-standalone-{suffix}")
        code_missing = plan("飞书未提供控制号", "")
        dangling = plan("无效关联", own_change.change_code, change_id=uuid4())
        db.add_all(
            [renamed, legacy, conflict, hidden, standalone, code_missing, dangling]
        )
        await db.flush()

        ensure_agent_tools_registered()
        executor = ToolExecutor()
        grant = SimpleNamespace(
            page_key="quality:change:change-action-plans",
            data_scope=PageDataScopeInput(
                scope_type="departments", department_ids=[department_id]
            ),
            visible_sections=(),
        )
        monkeypatch.setattr(
            executor, "_resolve_tool_page_grant", AsyncMock(return_value=grant)
        )
        push = AsyncMock()
        pull = AsyncMock()
        remind = AsyncMock()
        monkeypatch.setattr(change_action_plan, "_sync_plan_to_feishu", push)
        monkeypatch.setattr(change_action_plan.feishu_sync, "search_records", pull)
        monkeypatch.setattr(
            change_action_plan, "send_change_action_plan_reminder", remind
        )
        monkeypatch.setattr(
            change_action_plan,
            "load_change_action_plan_due_config",
            AsyncMock(return_value=ChangeActionPlanDueConfig()),
        )

        async def invoke(operation, params=None):
            spec = executor.registry.require(f"quality.{operation}")
            assert grant.page_key in spec.page_keys
            request = AgentToolExecuteRequest(
                operation=spec.name,
                params=params or {},
                subject=AgentTrustedSubject(
                    tenant_id="demo", user_id=actor.id, source="web"
                ),
            )
            response = await executor._invoke_tool(
                db,
                spec=spec,
                request=request,
                validated=spec.input_model.model_validate(request.params),
                session_id=None,
                user_id=actor.id,
                user=actor,
                agent_service=None,
            )
            return response.data

        visible_ids = {str(renamed.id), str(legacy.id)}
        listed = await invoke("list_change_action_plans")
        assert listed["total"] == 2
        assert {str(row["id"]) for row in listed["items"]} == visible_ids
        linked = await invoke(
            "list_change_action_plans_by_change", {"change_id": own_change.id}
        )
        assert {str(row["id"]) for row in linked} == visible_ids
        assert await repository.get_change_action_plan_counts_by_change_ids(
            db, [own_change.id, hidden_change.id]
        ) == {str(own_change.id): 2, str(hidden_change.id): 1}
        for unavailable in (conflict, dangling):
            with pytest.raises(NotFoundException):
                await invoke("sync_change_action_plan", {"plan_id": unavailable.id})
        with pytest.raises(ForbiddenException):
            await invoke("sync_change_action_plan", {"plan_id": hidden.id})
        with pytest.raises(AppException) as mismatched:
            await invoke(
                "create_change_action_plan",
                {
                    "change_code": hidden_change.change_code,
                    "change_id": own_change.id,
                    "project_name": "伪造关联",
                },
            )
        assert mismatched.value.status_code == 409
        with pytest.raises(AppException) as denied:
            await invoke("sync_change_action_plans_from_feishu")
        assert denied.value.status_code == 403
        pull.assert_not_awaited()
        push.assert_not_awaited()
        await invoke("run_change_action_plan_reminders")
        assert {str(call.args[1].id) for call in remind.await_args_list} == visible_ids

        created = await invoke(
            "create_change_action_plan",
            {"change_code": own_change.change_code, "project_name": "验证关联"},
        )
        assert created["change_id"] == own_change.id
        push.assert_awaited_once()

        grant.data_scope = PageDataScopeInput(scope_type="all")
        pull.return_value = "test-source", [
            {
                "record_id": renamed.feishu_record_id,
                "fields": {
                    "变更控制号": renamed.change_code,
                    "项目名称": renamed.project_name,
                },
            }
        ]
        result = await invoke("sync_change_action_plans_from_feishu")
        assert result["synced"] == 1
        assert renamed.change_id == own_change.id
