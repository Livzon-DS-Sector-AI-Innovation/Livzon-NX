from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.modules.agent import api
from app.modules.agent.access_scope import AgentAccessScopeService
from app.modules.research.models import ResearchProject
from app.platform.identity import deps
from app.platform.identity.models import User, UserPageGrant
from app.platform.identity.rbac import seed_menus


@pytest.mark.asyncio
async def test_research_query_page_scope_and_projection(db_session):
    await seed_menus(db_session)
    marker = uuid4().hex
    user = User(name="查询", role="user", tenant_key="local")
    denied = User(name="未授权", role="user", tenant_key="local")
    db_session.add_all([user, denied])
    await db_session.flush()
    db_session.add(
        UserPageGrant(
            user_id=user.id,
            page_key="rd:projects",
            permissions=["access", "query"],
            scope_type="not_applicable",
        )
    )
    for n in range(3):
        db_session.add(
            ResearchProject(
                project_no=marker + str(n),
                name=marker,
                stage="验证",
                status="进行中",
                leader="隐私",
                is_deleted=n == 2,
            )
        )
    await db_session.flush()
    for actor in (user, denied):
        await AgentAccessScopeService().synchronize(db_session, user_id=actor.id)
    app = FastAPI()
    app.include_router(api.router, prefix="/agent")
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[deps.get_current_user] = lambda: user
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:

        async def call(operation, params):
            return await client.post(
                "/agent/control/tools/execute",
                json={"operation": operation, "params": params},
            )

        operation = "research.list_projects"
        params = {
            "keyword": marker,
            "stage": "验证",
            "status": "进行中",
            "page_size": 1,
        }
        resp = await call(operation, params)
        assert resp.status_code == 200, resp.text
        payload = resp.json()["data"]
        assert payload["ok"] and not payload["requires_confirmation"]
        result = payload["data"]
        assert result["total"] == 2 and len(result["items"]) == 1
        assert "leader" not in result["items"][0]
        assert (await call(operation, {**params, "page": 3})).json()["data"]["data"][
            "items"
        ] == []
        app.dependency_overrides[deps.get_current_user] = lambda: denied
        assert (await call(operation, params)).status_code == 403
