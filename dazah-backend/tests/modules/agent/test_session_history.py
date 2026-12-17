from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.database import get_db
from app.modules.agent import api, session_title
from app.modules.agent.audit_service import AgentAuditService
from app.modules.agent.models import AgentConfirmation
from app.modules.agent.repository import AgentRepository
from app.modules.agent.runtime_models import RuntimeInteraction, RuntimeRun
from app.platform.audit.models import AuditLog
from app.platform.identity.deps import require_current_user
from app.platform.identity.models import User


@pytest.fixture
async def history(db_session):
    owner, other = [
        User(
            name="测试",
            username=str(uuid4()),
            role="user",
            status="active",
            auth_source="local",
        )
        for _ in range(2)
    ]
    db_session.add_all([owner, other])
    await db_session.flush()
    repo = AgentRepository()
    web, feishu, foreign = [
        await repo.create_session(
            db_session,
            user_id=user.id,
            context={"channel": channel, "_history_pin": True, "_history_name": "注入"},
            title=title,
        )
        for user, channel, title in [
            (owner, "web", "生产概况"),
            (owner, "feishu", "飞书日报"),
            (other, "web", "其他用户"),
        ]
    ]
    web.status = "archived"
    for i, (role, text, version) in enumerate(
        [
            ("user", "甲" * 200 + "ABC%_培训", 0),
            ("assistant", "最近答复", 0),
            ("assistant", "过期权限", 1),
            ("tool", "内部工具", 0),
        ]
    ):
        message = await repo.add_message(
            db_session,
            session_id=web.id,
            user_id=owner.id,
            role=role,
            content=text,
            metadata={"grant_version": owner.grant_version + version},
        )
        message.created_at = datetime.now(UTC) - timedelta(days=10 - i)
    for delta in (1, -1):
        db_session.add(
            AgentConfirmation(
                session_id=web.id,
                user_id=owner.id,
                summary="确认",
                operation="test",
                expires_at=datetime.now(UTC) + timedelta(days=delta),
            )
        )
    await db_session.flush()
    app = FastAPI()
    app.include_router(api.router, prefix="/agent")
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[require_current_user] = lambda: owner
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test/agent/"
    ) as client:
        yield client, web, feishu, foreign


async def listing(client, **params):
    response = await client.get("sessions", params=params)
    assert response.status_code == 200
    return response.json()["data"]


@pytest.mark.anyio
async def test_search_is_literal_owner_scoped_and_grant_filtered(history):
    client, web, feishu, _ = history
    first = await listing(client, page_size=1)
    assert first["total"] == 2 and first["items"][0]["id"] == str(feishu.id)
    oldest = await listing(client, page_size=1, order="oldest")
    second = await listing(client, page=2, page_size=1)
    assert oldest["items"] == second["items"]
    [hit] = (await listing(client, q="abc%_", channel="web"))["items"]
    assert hit["id"] == str(web.id) and hit["title"] == "生产概况"
    assert hit["last_message_preview"] == "最近答复"
    assert "ABC%_培训" in hit["match_preview"]
    assert not hit["pinned"] and hit["pending_confirmation_count"] == 1
    for q in ("内部工具", "过期权限", "其他用户", "甲%_", "注入"):
        assert (await listing(client, q=q))["total"] == 0
    assert (await listing(client, q="培训", channel="feishu"))["total"] == 0
    for params in [{"q": "x" * 101}, {"q": "\0"}, {"view": "other"}]:
        assert (await client.get("sessions", params=params)).status_code == 422


@pytest.mark.anyio
async def test_purchase_count_matches_restorable_run_scope(history, db_session):
    client, _, session, _ = history
    owner = await db_session.get(User, session.user_id)
    tenant = owner.tenant_key or "default"
    for scope, version in [(tenant, 0), ("different", 0), (tenant, 1)]:
        message = await AgentRepository().add_message(
            db_session,
            session_id=session.id,
            user_id=owner.id,
            role="user",
            content="补货",
            metadata={"grant_version": owner.grant_version + version},
        )
        run = RuntimeRun(
            user_id=owner.id,
            tenant_id=scope,
            session_version=owner.session_version,
            session_id=session.id,
            message_id=message.id,
            status="waiting_confirmation",
            request_key=str(uuid4()),
            request_hash="a" * 64,
        )
        db_session.add(run)
        await db_session.flush()
        for revision, decision in [(1, "revise"), (2, None)]:
            db_session.add(
                RuntimeInteraction(
                    run_id=run.id,
                    revision=revision,
                    kind="purchase",
                    decision=decision,
                    expires_at=datetime.now(UTC) + timedelta(minutes=5),
                )
            )
    await db_session.flush()
    [item] = (await listing(client, view="pending", channel="feishu"))["items"]
    assert item["pending_confirmation_count"] == 1
    detail = (await client.get(f"sessions/{session.id}")).json()["data"]
    assert detail["session"]["pending_confirmation_count"] == 1
    assert detail["active_run"]


@pytest.mark.anyio
async def test_bulk_history_is_atomic_reversible_and_keeps_pending(history):
    client, web, feishu, foreign = history
    ids = [str(web.id), str(feishu.id)]

    async def change(action, selected=ids, **extra):
        return await client.post(
            "sessions/organize",
            json={
                "action": action,
                "session_ids": selected,
                **extra,
            },
        )

    assert (await change("pin", [ids[0], str(foreign.id)])).status_code == 404
    assert (await listing(client, view="pinned"))["total"] == 0
    for invalid in [[], ids * 2, [str(uuid4()) for _ in range(51)]]:
        assert (await change("archive", invalid)).status_code == 422
    assert (await change("rename", name="测试")).status_code == 422
    assert (await change("rename", ids[:1], name="  ")).status_code == 422
    assert (await change("pin", ids[:1])).status_code == 200
    assert (await listing(client))["items"][0]["id"] == ids[0]
    assert (await change("archive")).json()["data"]["updated"] == 2
    assert (await listing(client))["total"] == 0
    assert (await listing(client, view="archived"))["total"] == 2
    [item] = (await listing(client, view="pending"))["items"]
    assert item["history_archived"] and item["pinned"]
    assert (await change("restore")).status_code == 200
    assert (await change("unpin")).status_code == 200
    assert (await listing(client, view="pinned"))["total"] == 0
    assert (await listing(client))["total"] == 2
    assert web.status == "archived" and feishu.status == "active"


async def organize(client, action, *sessions):
    return await client.post(
        "sessions/organize",
        json={
            "action": action,
            "session_ids": [str(session.id) for session in sessions],
        },
    )


@pytest.mark.anyio
async def test_delete_requires_owner_explicit_archive_and_idle_session(
    history, db_session
):
    client, web, feishu, foreign = history
    assert (await organize(client, "delete", feishu)).status_code == 409
    assert (await organize(client, "archive", web, feishu)).status_code == 200
    assert (await organize(client, "delete", feishu, foreign)).status_code == 404
    assert (await organize(client, "delete", feishu, web)).status_code == 409
    assert (await listing(client, view="archived"))["total"] == 2
    assert (await organize(client, "delete", feishu)).json()["data"]["updated"] == 1
    assert (await client.get(f"sessions/{feishu.id}")).status_code == 404
    assert (
        await client.post(f"sessions/{feishu.id}/summarize-title")
    ).status_code == 404
    for action in ("restore", "delete", "pin"):
        assert (await organize(client, action, feishu)).status_code == 404
    assert (await listing(client, view="archived", q="飞书"))["total"] == 0
    assert (await listing(client, view="pending"))["total"] == 1
    await db_session.refresh(feishu)
    assert feishu.is_deleted and feishu.updated_by == feishu.user_id
    assert not foreign.is_deleted
    audit = await db_session.scalar(
        select(AuditLog).where(
            AuditLog.user_id == feishu.user_id,
            AuditLog.action == "delete_archived_agent_sessions",
        )
    )
    assert audit.extra == {"session_ids": [str(feishu.id)]}
    assert await AgentAuditService().get_session_detail(
        db_session, session_id=feishu.id
    )
    foreign.is_deleted = True
    await db_session.flush()
    assert (
        await AgentAuditService().get_session_detail(db_session, session_id=foreign.id)
        is None
    )


@pytest.mark.anyio
async def test_bulk_delete_is_atomic_and_keeps_audit_messages(history, db_session):
    client, web, feishu, _ = history
    for item in await AgentRepository().list_session_confirmations(
        db_session, session_id=web.id
    ):
        item.expires_at = datetime.now(UTC) - timedelta(days=1)
    await db_session.flush()
    # Starting a new conversation marks status archived without a manual archive.
    assert web.status == "archived"
    assert (await organize(client, "archive", feishu)).status_code == 200
    assert (await organize(client, "delete", feishu, web)).status_code == 409
    assert (await organize(client, "archive", web)).status_code == 200
    assert (await organize(client, "pin", web, feishu)).status_code == 200
    assert (await organize(client, "delete", web, feishu)).json()["data"][
        "updated"
    ] == 2
    for view in ("recent", "archived", "pinned", "pending"):
        assert (await listing(client, view=view))["total"] == 0
    audit = AgentAuditService()
    page = await audit.list_sessions(
        db_session, page=1, page_size=20, user_id=web.user_id
    )
    assert page.total == 2
    detail = await audit.get_session_detail(db_session, session_id=web.id)
    assert detail and len(detail.messages) == 4


@pytest.mark.anyio
async def test_delete_protects_unfinished_runs(history, db_session):
    client, _, session, _ = history
    assert (await organize(client, "archive", session)).status_code == 200
    owner = await db_session.get(User, session.user_id)
    message = await AgentRepository().add_message(
        db_session,
        session_id=session.id,
        user_id=owner.id,
        role="user",
        content="补货",
        metadata={"grant_version": owner.grant_version},
    )
    run = RuntimeRun(
        user_id=owner.id,
        tenant_id=owner.tenant_key or "default",
        session_version=owner.session_version,
        session_id=session.id,
        message_id=message.id,
        request_key=str(uuid4()),
        request_hash="a" * 64,
    )
    db_session.add(run)
    for status in (
        "queued",
        "running",
        "recovering",
        "waiting_input",
        "waiting_confirmation",
        "waiting_approval",
    ):
        run.status = status
        await db_session.flush()
        assert (await organize(client, "delete", session)).status_code == 409
    run.status = "completed"
    await db_session.flush()
    assert (await organize(client, "delete", session)).status_code == 200
    assert not run.is_deleted


@pytest.mark.anyio
async def test_manual_title_wins_without_losing_ai_title(
    history, monkeypatch, db_session
):
    client, web, _, _ = history
    chat = AsyncMock(return_value="培训复盘")
    monkeypatch.setattr(session_title, "llm_client", SimpleNamespace(chat=chat))
    path = f"sessions/{web.id}/summarize-title"
    await db_session.refresh(web)
    original_time = web.updated_at
    assert (await client.post(path)).status_code == 200
    target = {"session_ids": [str(web.id)]}
    assert (
        await client.post(
            "sessions/organize",
            json={
                **target,
                "action": "rename",
                "name": "  月度计划  ",
            },
        )
    ).status_code == 200
    [item] = (await listing(client, q="月度"))["items"]
    assert item["title_customized"] and item["title"] == "月度计划"
    assert (await client.post(path)).status_code == 409
    assert (
        await client.post(
            "sessions/organize",
            json={
                **target,
                "action": "reset_title",
            },
        )
    ).status_code == 200
    [item] = (await listing(client, q="复盘"))["items"]
    assert item["title_generated"] and not item["title_customized"]
    await db_session.refresh(web)
    assert web.updated_at == original_time
    chat.assert_awaited_once()
