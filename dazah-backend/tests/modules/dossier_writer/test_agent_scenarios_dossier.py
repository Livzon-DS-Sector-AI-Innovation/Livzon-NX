from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.modules.agent import api
from app.modules.agent.access_scope import AgentAccessScopeService
from app.modules.dossier_writer.models import DossierChapter, ProductDossier
from app.platform.identity import deps
from app.platform.identity.models import User, UserPageGrant
from app.platform.identity.rbac import seed_menus


@pytest.mark.asyncio
async def test_dossier_query_page_scope_and_projection(db_session):
    await seed_menus(db_session)
    marker = uuid4().hex
    user = User(name="查询", role="user", tenant_key="local")
    denied = User(name="未授权", role="user", tenant_key="local")
    db_session.add_all([user, denied])
    await db_session.flush()
    db_session.add(
        UserPageGrant(
            user_id=user.id,
            page_key="registration:dossier-writer",
            permissions=["access", "query"],
            scope_type="all",
        )
    )
    dossier = ProductDossier(
        product_name=marker,
        sterile_type="无菌",
        manufacturer="测试",
        working_path="private",
    )
    db_session.add(dossier)
    await db_session.flush()
    for n in range(2):
        db_session.add(
            DossierChapter(
                product_dossier_id=dossier.id,
                chapter_title=marker,
                working_file="private",
                is_deleted=bool(n),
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

        operation = "registration.list_dossiers"
        params = {"keyword": marker}
        resp = await call(operation, params)
        assert resp.status_code == 200, resp.text
        payload = resp.json()["data"]
        assert payload["ok"] and not payload["requires_confirmation"]
        result = payload["data"]
        assert result["total"] == 1 and result["items"][0]["chapter_count"] == 1
        assert "private" not in resp.text
        chapter = await call(
            "registration.list_dossier_chapters", {"dossier_id": str(dossier.id)}
        )
        assert (
            chapter.json()["data"]["data"]["total"] == 1
            and "private" not in chapter.text
        )
        assert (await call(operation, {"keyword": uuid4().hex})).json()["data"]["data"][
            "total"
        ] == 0
        app.dependency_overrides[deps.get_current_user] = lambda: denied
        assert (await call(operation, params)).status_code == 403
