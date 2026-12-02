"""Exercise the registered Change tools against the local ledger."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException, ForbiddenException
from app.modules.agent.schemas import AgentToolExecuteRequest, AgentTrustedSubject
from app.modules.agent.tool_registration import ensure_agent_tools_registered
from app.modules.agent.tools import ToolExecutor
from app.modules.quality.models import ChangeActionPlan, ChangeControl, Deviation
from app.modules.quality.schemas import CreateAttachmentReviewRequest
from app.modules.quality.service import (
    attachment_reviews,
    change_action_plan,
    quality_change,
    quality_feishu_pages,
    quality_statistics,
)
from app.platform.identity.models import Department, User
from app.platform.identity.schemas import PageDataScopeInput

TECHNICAL_LEDGER = "quality:change:change-ledger"
FILE_LEDGER = "quality:change:file-change-ledger"


@pytest.mark.anyio
async def test_change_tools_share_ledger_scope_and_numbering(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = await db_session.connection()
    async with AsyncSession(
        bind=connection,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    ) as db:
        suffix = uuid4().hex[:12]
        department_id = f"dept-{suffix}"
        own = Department(name=f"本部-{suffix}", feishu_department_id=department_id)
        actor = User(id=uuid4(), role="user", department=own.name)
        technical_code = await quality_change.generate_next_change_code(db, "technical")
        file_code = await quality_change.generate_next_change_code(db, "file")
        deleted = ChangeControl(
            change_code=technical_code, applicant_department=own.name, is_deleted=True
        )
        local = ChangeControl(
            change_code=f"TECH-{suffix}", applicant_department=own.name
        )
        outside = ChangeControl(
            change_code=f"OTHER-{suffix}", applicant_department=f"外部-{suffix}"
        )
        file_change = ChangeControl(
            change_code=f"FILE-{suffix}",
            change_type="file",
            applicant_department=own.name,
        )
        now = datetime.now(UTC)
        today = now.date()
        changes = [deleted, local, outside, file_change]
        db.add_all([own, *changes])
        db.add_all(
            [
                ChangeActionPlan(
                    change_code=row.change_code,
                    project_name=f"此批测试-{index}",
                    deadline_date=today - timedelta(days=3),
                    reminder_confirmed_at=now if row is local else None,
                )
                for index, row in enumerate(changes)
            ]
        )
        db.add(
            ChangeActionPlan(
                change_code=local.change_code,
                project_name="已完成的变更计划",
                deadline_date=today - timedelta(days=5),
                status="已完成",
            )
        )
        await db.flush()

        ensure_agent_tools_registered()
        executor = ToolExecutor()
        sync = AsyncMock()
        monkeypatch.setattr(quality_feishu_pages, "sync_change_to_feishu", sync)

        async def invoke(
            operation, params=None, *, page=TECHNICAL_LEDGER, handler=None
        ):
            spec = executor.registry.require(operation)
            assert page in spec.page_keys
            grant = SimpleNamespace(
                page_key=page,
                visible_sections=(),
                data_scope=PageDataScopeInput(
                    scope_type="departments", department_ids=[department_id]
                ),
            )
            monkeypatch.setattr(
                executor, "_resolve_tool_page_grant", AsyncMock(return_value=grant)
            )
            if handler is not None:
                from dataclasses import replace

                spec = replace(spec, handler=handler)
            request = AgentToolExecuteRequest(
                operation=operation,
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

        listed = await invoke("quality.list_changes")
        assert listed["total"] == 1
        assert listed["items"][0]["change_code"] == local.change_code
        files = await invoke("quality.list_changes", page=FILE_LEDGER)
        assert [row["change_code"] for row in files["items"]] == [
            file_change.change_code
        ]

        for inaccessible in (outside, file_change):
            params = {"change_id": str(inaccessible.id)}
            with pytest.raises((HTTPException, ForbiddenException)):
                await invoke("quality.get_change", params)
            with pytest.raises((HTTPException, ForbiddenException)):
                await invoke(
                    "quality.update_change", {**params, "change_content": "测试"}
                )
        sync.assert_not_awaited()

        stats = await invoke("quality.get_change_statistics")
        assert stats["total"] == 1
        assert stats["action_plan_total"] == 2
        assert stats["action_plan_overdue"] == stats["action_plan_confirmed"] == 1
        assert stats["department_distribution"] == [{"name": own.name, "count": 1}]

        async def dashboard_services(context, _data):
            return {
                "stats": (
                    await quality_statistics.get_change_statistics(context.db)
                ).model_dump(),
                "due": await change_action_plan.get_change_action_plan_due_status(
                    context.db, today=today, lead_days=1
                ),
            }

        dashboard = await invoke(
            "quality.get_change_statistics", handler=dashboard_services
        )
        assert dashboard["stats"] == stats
        assert dashboard["due"]["total_count"] == 2
        assert [item["change_code"] for item in dashboard["due"]["overdue"]] == [
            local.change_code
        ]

        with pytest.raises(AppException, match="控制号已存在") as duplicate:
            await invoke("quality.create_change", {"change_code": technical_code})
        assert duplicate.value.status_code == 409
        with pytest.raises(ForbiddenException):
            await invoke("quality.create_change", {"change_type": "file"})
        next_technical = await invoke("quality.get_next_change_code")
        assert next_technical["change_code"] != technical_code
        next_file = await invoke("quality.get_next_change_code", page=FILE_LEDGER)
        assert next_file["change_code"] == file_code
        created_file = await invoke("quality.create_change", page=FILE_LEDGER)
        assert created_file["code"] == file_code
        sync.assert_not_awaited()
        created = await invoke("quality.create_change")
        assert created["code"] == next_technical["change_code"]
        sync.assert_awaited_once()
        monkeypatch.setattr(
            quality_change.repository,
            "get_change_by_code_include_deleted",
            AsyncMock(return_value=None),
        )
        with pytest.raises(AppException, match="控制号已存在") as conflict:
            await invoke("quality.create_change", {"change_code": created["code"]})
        assert conflict.value.status_code == 409
        sync.assert_awaited_once()
        assert (await invoke("quality.list_changes"))["total"] == 2


@pytest.mark.anyio
async def test_attachment_review_aggregate_owns_list_create_and_delete(
    db_session: AsyncSession,
) -> None:
    from app.modules.quality import service

    assert service.list_attachment_reviews is attachment_reviews.list_attachment_reviews
    assert (
        service.create_attachment_review is attachment_reviews.create_attachment_review
    )
    assert (
        service.delete_attachment_review is attachment_reviews.delete_attachment_review
    )
    deviation = Deviation(deviation_code=f"REVIEW-{uuid4().hex}", title="附件审核偏差")
    reviewer = User(
        username=f"reviewer-{uuid4().hex}",
        name="附件审核人",
        role="user",
        status="active",
        auth_source="local",
    )
    db_session.add_all([deviation, reviewer])
    await db_session.flush()
    payload = CreateAttachmentReviewRequest(
        deviation_id=deviation.id,
        attachment_url="https://example.test/attachment",
        content="检查附件",
    )
    created = await service.create_attachment_review(
        db_session, payload, str(reviewer.id)
    )
    listed = await service.list_attachment_reviews(
        db_session, deviation_id=deviation.id
    )
    assert [item["id"] for item in listed] == [created["id"]]
    await service.delete_attachment_review(db_session, created["id"])
    assert (
        await service.list_attachment_reviews(db_session, deviation_id=deviation.id)
        == []
    )
