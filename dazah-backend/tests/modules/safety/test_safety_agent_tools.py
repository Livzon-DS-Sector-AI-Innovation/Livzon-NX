from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.agent import api
from app.modules.agent.access_scope import AgentAccessScopeService
from app.modules.agent.models import AgentToolCall
from app.modules.safety.agent_tools import HAZARD_LEDGER_PAGE
from app.modules.safety.models import HazardReport, MiaoWorkPermit, SafetyCheck
from app.platform.audit.models import AuditLog
from app.platform.identity import deps
from app.platform.identity.models import Department, User, UserPageGrant
from app.platform.identity.rbac import seed_menus


@pytest.mark.asyncio
async def test_safety_agent_uses_department_scope_for_rows_details_and_statistics(
    db_session: AsyncSession,
) -> None:
    await seed_menus(db_session)
    marker = uuid4().hex
    department = Department(feishu_department_id=marker, name=f"授权部门-{marker}")
    actor = User(name="隐患查询测试员", role="user", tenant_key="local")
    db_session.add_all([department, actor])
    await db_session.flush()
    grant = UserPageGrant(
        user_id=actor.id,
        page_key=HAZARD_LEDGER_PAGE,
        permissions=["access", "query"],
        scope_type="departments",
        department_ids=[marker],
    )
    now = datetime.now(UTC)

    def hazard(suffix: str, owner: str, *, deleted: bool = False) -> HazardReport:
        return HazardReport(
            hazard_no=f"{marker}-{suffix}",
            description="模拟隐患" * 150,
            department=owner,
            hazard_type="unsafe_condition",
            hazard_level="general",
            discovered_at=now,
            deadline=now - timedelta(days=1),
            status="open",
            rectification_status="pending",
            discovered_by_name="不应发送给模型的姓名",
            defect_photos='["internal-photo-reference"]',
            is_deleted=deleted,
        )

    visible = hazard("visible", department.name)
    hidden = hazard("outside", f"未授权部门-{marker}")
    deleted = hazard("deleted", department.name, deleted=True)
    db_session.add_all([grant, visible, hidden, deleted])
    await db_session.flush()
    scopes = AgentAccessScopeService()
    await scopes.synchronize(db_session, user_id=actor.id, actor_id=actor.id)

    app = FastAPI()
    app.include_router(api.router, prefix="/agent")
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[deps.get_current_user] = lambda: actor
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        url = "/agent/control/tools/execute"
        response = await client.post(
            url,
            json={
                "operation": "safety.list_hazards",
                "params": {
                    "keyword": marker,
                    "hazard_level": "general",
                    "page_size": 1,
                },
            },
        )
        assert response.status_code == 200
        result = response.json()["data"]
        assert result["ok"] and not result["requires_confirmation"]
        assert result["meta"]["page_key"] == HAZARD_LEDGER_PAGE
        assert result["data"]["total"] == 1
        assert result["data"]["page_size"] == 1
        (row,) = result["data"]["items"]
        assert row["id"] == str(visible.id)
        assert len(row["description"]) == 500
        assert "discovered_by_name" not in row
        assert "defect_photos" not in row

        for record, status_code in [(visible, 200), (hidden, 404), (deleted, 404)]:
            detail = await client.post(
                url,
                json={
                    "operation": "safety.get_hazard",
                    "params": {"hazard_id": str(record.id)},
                },
            )
            assert detail.status_code == status_code
            if status_code == 200:
                assert detail.json()["data"]["data"] == row

        stats = await client.post(url, json={"operation": "safety.get_hazard_stats"})
        assert stats.status_code == 200
        data = stats.json()["data"]["data"]
        assert (data["total"], data["pending"], data["overdue"]) == (1, 1, 1)

        invalid = await client.post(
            url,
            json={
                "operation": "safety.list_hazards",
                "params": {"page_size": 101},
            },
        )
        assert invalid.status_code == 200
        assert invalid.json()["data"]["ok"] is False
        assert invalid.json()["data"]["meta"]["validation"] == "failed"

        grant.permissions = ["access"]
        await db_session.flush()
        await scopes.synchronize(db_session, user_id=actor.id, actor_id=actor.id)
        denied = await client.post(url, json={"operation": "safety.list_hazards"})
        assert denied.status_code == 403

    await db_session.flush()
    tool_call = await db_session.scalar(
        select(AgentToolCall).where(
            AgentToolCall.operation == "safety.list_hazards",
            AgentToolCall.status == "succeeded",
            AgentToolCall.request_payload["subject"]["user_id"].as_string()
            == str(actor.id),
        )
    )
    assert tool_call is not None
    audit = await db_session.scalar(
        select(AuditLog).where(
            AuditLog.user_id == actor.id,
            AuditLog.path == "agent://tools/safety.list_hazards",
            AuditLog.status_code == 200,
        )
    )
    assert audit is not None
    assert audit.extra["status"] == "succeeded"


@pytest.mark.asyncio
async def test_agent_reads_scoped_safety_checks_and_minimal_permit_status(
    db_session: AsyncSession,
) -> None:
    await seed_menus(db_session)
    marker = uuid4().hex
    dept = Department(feishu_department_id=marker, name=f"安全检查-{marker}")
    actor = User(name="安全检查工具测试员", role="user", tenant_key="local")
    db_session.add_all([dept, actor])
    await db_session.flush()
    permit_no = f"TEST-{marker.upper()}"
    permit = MiaoWorkPermit(
        permit_no=permit_no,
        permit_type="DH",
        status="pending",
        applicant_name="应隐藏姓名",
        steps=[{"signatureUrl": "synthetic-private-data"}],
    )
    check = SafetyCheck(
        check_no=f"{marker}-visible",
        department=dept.name,
        check_date=datetime.now(UTC),
        result="need_rectification",
        inspector_name="应隐藏姓名",
    )
    permit_grant = UserPageGrant(
        user_id=actor.id,
        page_key="safety:ops-safety:work-permits",
        permissions=["access", "query"],
        scope_type="not_applicable",
    )
    db_session.add_all(
        [
            permit,
            check,
            permit_grant,
            UserPageGrant(
                user_id=actor.id,
                page_key="safety:training-check:safety-check",
                permissions=["access", "query"],
                scope_type="departments",
                department_ids=[marker],
            ),
            SafetyCheck(
                check_no=f"{marker}-hidden",
                department=f"未授权-{marker}",
                check_date=datetime.now(UTC),
            ),
        ]
    )
    await db_session.flush()
    scopes = AgentAccessScopeService()
    await scopes.synchronize(db_session, user_id=actor.id, actor_id=actor.id)
    app = FastAPI()
    app.include_router(api.router, prefix="/agent")
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[deps.get_current_user] = lambda: actor
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        url = "/agent/control/tools/execute"
        checks = await client.post(url, json={"operation": "safety.list_checks"})
        assert checks.status_code == 200
        data = checks.json()["data"]["data"]
        assert data["total"] == 1
        (row,) = data["items"]
        assert row["id"] == str(check.id) and row["result"] == "need_rectification"
        assert "inspector_name" not in row

        request = {
            "operation": "safety.list_work_permit_status",
            "params": {"permit_no": permit_no.lower()},
        }
        permits = await client.post(url, json=request)
        assert permits.status_code == 200
        (row,) = permits.json()["data"]["data"]["items"]
        assert row["id"] == str(permit.id) and row["status"] == "pending"
        assert {"applicant_name", "steps", "content"}.isdisjoint(row)
        permit_grant.permissions = ["access"]
        await db_session.flush()
        await scopes.synchronize(db_session, user_id=actor.id, actor_id=actor.id)
        denied = await client.post(url, json=request)
        assert denied.status_code == 403
