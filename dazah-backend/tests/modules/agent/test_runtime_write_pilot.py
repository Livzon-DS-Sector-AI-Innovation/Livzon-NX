from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.database import get_db
from app.modules.agent.capability_view import AgentCapabilityViewService
from app.modules.agent.write_pilot import require_pilot_grant
from app.modules.agent.write_pilot_api import router
from app.platform.audit.models import AuditLog
from app.platform.identity.deps import get_current_user
from app.platform.identity.models import Department, User, UserPageGrant


async def test_write_pilot_management_leaves_manual_grants_unchanged(db_session):
    app = FastAPI()
    app.include_router(router)
    tenant = uuid4().hex
    admin = User(name="试点管理员", role="admin", tenant_key=tenant)
    pilot = User(name="试点人员", tenant_key=tenant)
    peer = User(name="同部门非试点人员", tenant_key=tenant)
    other_tenant = User(name="其他租户人员", tenant_key=uuid4().hex)
    department = Department(name=uuid4().hex, feishu_department_id=uuid4().hex)
    other = Department(name=uuid4().hex, feishu_department_id=uuid4().hex)
    db_session.add_all([admin, pilot, peer, other_tenant, department, other])
    await db_session.flush()
    operation = "hr.backfill_monthly_training"
    permissions = ["access", "query", "operate"]
    manual_grant = UserPageGrant(
        user_id=pilot.id,
        page_key="hr:training:plan-tracking",
        permissions=permissions,
        scope_type="departments",
        department_ids=[department.feishu_department_id, other.feishu_department_id],
    )
    db_session.add_all(
        [
            manual_grant,
            UserPageGrant(
                user_id=peer.id,
                page_key=manual_grant.page_key,
                permissions=permissions,
                scope_type="departments",
                department_ids=manual_grant.department_ids,
            ),
        ]
    )
    await db_session.flush()
    original_version = pilot.grant_version
    actor = admin

    async def db():
        yield db_session
        await db_session.flush()

    async def current_user():
        return actor

    app.dependency_overrides[get_db] = db
    app.dependency_overrides[get_current_user] = current_user
    path = "/write-pilot-grants"
    body = {
        "user_id": str(pilot.id),
        "department_id": str(department.id),
        "operation": operation,
    }

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        actor = peer
        assert (await client.post(path, json=body)).status_code == 403
        actor = admin
        assert (
            await client.post(path, json={**body, "user_id": str(other_tenant.id)})
        ).status_code == 404
        assert (
            await client.post(
                path, json={**body, "operation": "hr.review_monthly_training"}
            )
        ).status_code == 400
        created = await client.post(path, json=body)
        assert created.status_code == 200
        grant_id = created.json()["id"]
        assert (await client.post(path, json=body)).json()["id"] == grant_id
        assert (await client.get(path, params={"user_id": str(pilot.id)})).json() == [
            created.json()
        ]
        for user, state in ((pilot, "available"), (peer, "unauthorized")):
            view = await AgentCapabilityViewService().view(db_session, user=user)
            states = {item.operation: item.state for item in view.tools}
            assert states[operation] == state
            assert states["hr.review_monthly_training"] == "available"
        assert await require_pilot_grant(
            db_session,
            user=pilot,
            operation=operation,
            department=department.name,
        ) == UUID(grant_id)
        for user, target, tool in (
            (peer, department, operation),
            (admin, department, operation),
            (pilot, other, operation),
            (pilot, department, "procurement.correct_rejected_office_quantities"),
        ):
            with pytest.raises(HTTPException) as denied:
                await require_pilot_grant(
                    db_session,
                    user=user,
                    operation=tool,
                    department=target.name,
                )
            assert denied.value.status_code == 403
        assert (await client.delete(f"{path}/{grant_id}")).status_code == 204
        assert (await client.get(path)).json() == []
        replacement = await client.post(path, json=body)
        assert replacement.status_code == 200
        assert replacement.json()["id"] != grant_id
        for confirmed_grant in (grant_id, None):
            with pytest.raises(HTTPException) as stale:
                await require_pilot_grant(
                    db_session,
                    user=pilot,
                    operation=operation,
                    department=department.name,
                    confirmed_grant=confirmed_grant,
                    executing=True,
                )
            assert stale.value.status_code == 403
        assert await require_pilot_grant(
            db_session,
            user=pilot,
            operation=operation,
            department=department.name,
            confirmed_grant=replacement.json()["id"],
            executing=True,
        ) == UUID(replacement.json()["id"])
    await db_session.refresh(manual_grant)
    await db_session.refresh(pilot)
    assert manual_grant.permissions == permissions
    assert manual_grant.department_ids == [
        department.feishu_department_id,
        other.feishu_department_id,
    ]
    assert pilot.grant_version == original_version
    audit_grants = list(
        await db_session.scalars(
            select(AuditLog).where(
                AuditLog.resource_id == UUID(grant_id),
                AuditLog.user_id == admin.id,
            )
        )
    )
    assert {event.action for event in audit_grants} == {
        "grant_agent_write_pilot",
        "revoke_agent_write_pilot",
    }
