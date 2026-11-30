from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from app.core.database import get_db
from app.core.exceptions import AppException
from app.main import app_exception_handler
from app.modules.agent import runtime_api, runtime_experience, runtime_store
from app.modules.agent.access_scope import AgentAccessScopeService
from app.modules.agent.catalog import ToolCatalogService
from app.modules.agent.models import AgentMessage, AgentSession
from app.modules.agent.runtime_models import RuntimeEvent, RuntimeRun
from app.modules.agent.schemas import AgentChatRequest
from app.modules.agent.tool_registration import ensure_agent_tools_registered
from app.platform.identity.deps import require_current_user
from app.platform.identity.models import User

OPERATIONS = {"procurement.list_suppliers", "procurement.list_contract_records"}


@pytest.mark.asyncio
async def test_review_and_reuse_rechecks_state_owner_tenant_and_grant(
    mirror_session_factory, monkeypatch,
):
    factory = mirror_session_factory
    tenant = f"experience-{uuid4().hex}"
    owner = User(name="经验作者", tenant_key=tenant)
    reviewer = User(name="审核员", role="admin", tenant_key=tenant)
    peer = User(name="同租户其他用户", tenant_key=tenant)
    outsider = User(name="其他租户审核员", role="admin", tenant_key=f"{tenant}-other")
    users = (owner, reviewer, peer, outsider)
    ensure_agent_tools_registered()

    async def scope(*args, **kwargs):
        return None

    monkeypatch.setattr(AgentAccessScopeService, "get_current_scope", scope)

    async def make_run(db, user):
        return await runtime_store.create_run(
            db, request=AgentChatRequest(message="Private source marker"),
            user=user, key=str(uuid4()), impersonated=False,
        )

    async with factory.begin() as db:
        db.add_all(users)
        await db.flush()
        await ToolCatalogService().synchronize(db)
        source = await make_run(db, owner)
        source.status = "completed"
        for index, operation in enumerate(sorted(OPERATIONS), start=1):
            runtime_store.record(db, source, "tool_result", {
                "operation": operation, "child_id": f"1-{index}",
                "data": "private tool output",
            })
        runtime_store.record(db, source, "agent_aggregating", {"count": 2})
        runtime_store.record(db, source, "finished", {})
        unfinished = await make_run(db, owner)
        target = await make_run(db, owner)
        peer_target = await make_run(db, peer)
        ids = [user.id for user in users]

    actor_id = owner.id

    async def database():
        async with factory() as db:
            yield db

    async def actor():
        async with factory() as db:
            return await db.get(User, actor_id)

    async def learn(run, user, *, allowed=OPERATIONS):
        async with factory.begin() as db:
            active_user = await db.get(User, user.id)
            active_run = await db.get(RuntimeRun, run.id)
            return await runtime_experience.reuse_experience(
                db, active_run, active_user, OPERATIONS, allowed,
            )

    app = FastAPI()
    app.add_exception_handler(AppException, app_exception_handler)
    app.include_router(runtime_api.router)
    app.dependency_overrides.update({get_db: database, require_current_user: actor})
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test",
        ) as client:
            path = f"/experiences/{source.id}/decision"
            data = {"source_run_id": str(source.id)}
            unfinished_result = await client.post(
                "/experiences", json={"source_run_id": str(unfinished.id)},
            )
            assert unfinished_result.status_code == 409
            assert (
                unfinished_result.json()["detail"]["error_code"]
                == "AGENT_EXPERIENCE_NOT_ELIGIBLE"
            )
            result = await client.post("/experiences", json=data)
            assert result.status_code == 200
            pending = result.json()
            assert pending["status"] == "pending" and not pending["can_approve"]
            assert {step["operation"] for step in pending["steps"]} == OPERATIONS
            assert "private" not in result.text
            assert (await client.post("/experiences", json=data)).json() == pending
            assert await learn(target, owner) == []
            approval = {"revision": pending["revision"], "choice": "approve"}
            assert (await client.post(path, json=approval)).status_code == 403

            actor_id = outsider.id
            assert (await client.get("/experiences")).json()["items"] == []
            assert (await client.post(path, json=approval)).status_code == 404
            actor_id = peer.id
            assert (await client.get("/experiences")).json()["items"] == []
            assert (await client.post("/experiences", json=data)).status_code == 404
            actor_id = reviewer.id
            [visible] = (await client.get("/experiences")).json()["items"]
            assert visible["can_approve"] and visible["owner_name"] == owner.name
            reviewed = await client.post(path, json=approval)
            assert reviewed.status_code == 200
            assert reviewed.json()["status"] == "approved"
            approved = reviewed.json()
            assert (await client.post(path, json=approval)).json() == approved
            assert await learn(target, owner, allowed=set()) == []
            assert await learn(peer_target, peer) == []
            reused = await learn(target, owner)
            assert {step["operation"] for step in reused} == OPERATIONS

            async with factory.begin() as db:
                live_owner = await db.get(User, owner.id)
                live_owner.grant_version += 1
            assert await learn(target, owner) == []

            actor_id = owner.id
            stale = await client.post(
                path, json={"revision": pending["revision"], "choice": "withdraw"},
            )
            assert stale.status_code == 409
            final = await client.post(
                path, json={"revision": approved["revision"], "choice": "withdraw"},
            )
            assert final.status_code == 200 and final.json()["status"] == "withdrawn"
            assert await learn(target, owner) == []
            actor_id = reviewer.id
            assert (await client.post(path, json=approval)).status_code == 409

        async with factory() as db:
            history = (await db.scalars(select(RuntimeEvent).where(
                RuntimeEvent.run_id == source.id,
                RuntimeEvent.kind.in_(runtime_experience.STATES),
            ).order_by(RuntimeEvent.sequence))).all()
            assert [(event.kind, event.created_by) for event in history] == [
                (runtime_experience.PROPOSED, owner.id),
                (runtime_experience.APPROVED, reviewer.id),
                (runtime_experience.WITHDRAWN, owner.id),
            ]
            uses = (await db.scalars(select(RuntimeEvent).where(
                RuntimeEvent.run_id == target.id,
                RuntimeEvent.kind == "experience_reused",
            ))).all()
            assert len(uses) == 1 and uses[0].data["source_run_id"] == str(source.id)
    finally:
        async with factory.begin() as db:
            runs = select(RuntimeRun.id).where(RuntimeRun.user_id.in_(ids))
            sessions = select(AgentSession.id).where(AgentSession.user_id.in_(ids))
            await db.execute(delete(RuntimeEvent).where(RuntimeEvent.run_id.in_(runs)))
            await db.execute(delete(RuntimeRun).where(RuntimeRun.id.in_(runs)))
            await db.execute(
                delete(AgentMessage).where(AgentMessage.session_id.in_(sessions))
            )
            await db.execute(delete(AgentSession).where(AgentSession.id.in_(sessions)))
            await db.execute(delete(User).where(User.id.in_(ids)))
