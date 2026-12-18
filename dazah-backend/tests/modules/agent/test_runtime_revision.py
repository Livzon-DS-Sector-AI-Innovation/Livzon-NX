from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from dazah_agent_runtime.workflow import ProposedWrite
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import get_db
from app.modules.agent import runtime_api, runtime_revision
from app.modules.agent.access_scope import AgentAccessScopeService
from app.modules.agent.models import AgentConfirmation
from app.modules.agent.runtime_business import (
    checked_business_write,
    prepare_business_write,
)
from app.modules.agent.runtime_models import RuntimeEvent
from app.modules.agent.runtime_store import (
    DecisionIn,
    create_run,
    current_interaction,
    pause,
    payload_hash,
    submit_decision,
    utcnow,
)
from app.modules.agent.schemas import AgentChatRequest
from app.modules.agent.service import AgentService
from app.modules.agent.tool_registration import ensure_agent_tools_registered
from app.modules.agent.tools import tool_registry
from app.modules.production.models import ProductionPlan
from app.platform.identity.deps import require_current_user
from app.platform.identity.models import User


@pytest.fixture
async def revision_client(db_session, monkeypatch):
    ensure_agent_tools_registered()
    owner = User(name="Revision owner", role="admin")
    db_session.add(owner)
    await db_session.flush()
    grants = SimpleNamespace(tool_names=["production.create_plan"])
    monkeypatch.setattr(
        AgentAccessScopeService, "get_current_scope", AsyncMock(return_value=grants)
    )
    app = FastAPI()
    app.include_router(runtime_api.router)

    async def db():
        async with db_session.begin_nested():
            yield db_session

    app.dependency_overrides[get_db] = db
    app.dependency_overrides[require_current_user] = lambda: owner
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client, owner, grants


@pytest.mark.asyncio
async def test_replace_business_preview_and_confirm_only_the_new_snapshot(
    db_session, revision_client
):
    client, owner, grants = revision_client
    service = AgentService(get_settings())
    run = await create_run(
        db_session,
        request=AgentChatRequest(message="登记生产计划"),
        user=owner,
        key=str(uuid4()),
        impersonated=False,
    )
    product = f"revision-{run.id}"
    payload, old = await prepare_business_write(
        db_session,
        service,
        run,
        owner,
        ProposedWrite(
            operation="production.create_plan",
            page_key="production:plan:scheduling",
            arguments={
                "workshop": "原车间",
                "product_name": product,
                "plan_date": date.today().isoformat(),
            },
        ),
    )
    expiry = utcnow() + timedelta(minutes=2)
    await pause(db_session, run, "business_write", payload, expires_at=expiry)
    url = f"/runs/{run.id}"
    card = (await client.get(url)).json()["interaction"]
    assert card["editable_fields"]["workshop"] == "原车间"
    assert card["editable_fields"]["remarks"] == ""
    endpoint = f"{url}/interactions/{card['id']}"
    headers = {"Idempotency-Key": str(uuid4())}
    revision = {
        "revision": 1,
        "payload_hash": payload["payload_hash"],
        "changes": {"workshop": "新车间", "remarks": "复核过的参数"},
    }

    async def edit(**values):
        return await client.post(
            endpoint + "/revisions", headers=headers, json={**revision, **values}
        )

    assert (await edit(payload_hash="a" * 64)).status_code == 409
    assert (await edit(revision=2)).status_code == 409
    assert (await edit(changes={"page_key": "other"})).status_code == 403
    assert (await edit(changes={"workshop": ""})).status_code == 422
    assert (await edit(changes={"plan_date": "2026-02-31"})).status_code == 422
    assert (await edit(changes={"workshop": "原车间"})).status_code == 422
    assert (await edit(changes={"workshop": ["记录"]})).status_code == 422
    assert (await edit(choice="confirm")).status_code == 422
    grants.tool_names = []
    assert (await edit()).status_code == 403
    grants.tool_names = ["production.create_plan"]
    assert old.status == "pending"
    saved = await edit()
    assert saved.status_code == 200
    assert saved.json()["status"] == "waiting_confirmation"
    updated = saved.json()["interaction"]
    assert updated["revision"] == 2 and updated["id"] != card["id"]
    assert updated["payload"]["revised_fields"] == ["remarks", "workshop"]
    assert updated["expires_at"] == card["expires_at"]
    assert updated["payload"]["payload_hash"] != revision["payload_hash"]
    assert updated["payload"]["arguments"]["workshop"] == "新车间"
    assert updated["payload"]["arguments"]["product_name"] == product
    assert updated["payload"]["arguments"]["remarks"] == "复核过的参数"
    assert old.status == "cancelled"
    pending = await db_session.get(
        AgentConfirmation, UUID(updated["payload"]["confirmation_id"])
    )
    assert pending.status == "pending" and pending.expires_at == expiry
    assert (await edit()).json()["interaction"]["id"] == updated["id"]
    assert (await edit(changes={"workshop": "第三个车间"})).status_code == 409
    decision = {
        "revision": 1,
        "payload_hash": payload["payload_hash"],
        "choice": "confirm",
    }
    assert (
        await client.post(endpoint + "/decisions", headers=headers, json=decision)
    ).status_code == 404
    assert (
        await client.post(
            f"{url}/interactions/{updated['id']}/decisions",
            headers=headers,
            json={**decision, "revision": 2},
        )
    ).status_code == 409
    plans = select(ProductionPlan).where(ProductionPlan.product_name == product)
    assert await db_session.scalar(plans) is None
    events = list(
        await db_session.scalars(
            select(RuntimeEvent).where(RuntimeEvent.run_id == run.id)
        )
    )
    assert all("复核过的参数" not in str(event.data) for event in events)
    assert (
        len(
            [
                e
                for e in events
                if e.kind == "confirmation_revised" and e.created_by == owner.id
            ]
        )
        == 1
    )
    current = await current_interaction(db_session, run)
    await submit_decision(
        db_session,
        run,
        current.id,
        DecisionIn(
            choice="confirm",
            revision=2,
            payload_hash=updated["payload"]["payload_hash"],
        ),
        str(uuid4()),
        actor_id=owner.id,
    )
    confirmed, request, _ = await checked_business_write(
        db_session, service, run, current, owner
    )
    result = await service.tool_executor.execute_confirmed(
        db_session, request=request, current_user=owner, confirmation=confirmed
    )
    assert result.ok
    assert (await db_session.scalars(plans)).one().workshop == "新车间"


@pytest.mark.asyncio
async def test_replenishment_rechecks_evidence_without_changing_quantity_directly(
    db_session,
    revision_client,
    monkeypatch,
):
    client, owner, _ = revision_client
    monkeypatch.setattr(
        type(get_settings()),
        "agent_procurement_write_enabled",
        property(lambda _: True),
    )
    original = {
        "material_code": "T1",
        "department": "一部",
        "strategy": "conservative",
        "unit_price": "8",
    }
    run = await create_run(
        db_session,
        request=AgentChatRequest(message="模拟补货"),
        user=owner,
        key=str(uuid4()),
        impersonated=False,
        replenishment=original,
    )
    digest = payload_hash(original)
    await pause(
        db_session, run, "purchase", {"payload_hash": digest, "effect": "提交申请"}
    )
    current = await current_interaction(db_session, run)
    endpoint = f"/runs/{run.id}/interactions/{current.id}/revisions"
    facts = {
        "material_code": "T1",
        "material_name": "材料",
        "unit": "kg",
        "quantity": "4.0000",
        "available": "1",
        "safety": "5",
        "department": "一部",
        "open_requested": "0",
        "in_transit": "0",
        "unit_price": "9.25",
    }
    reader = AsyncMock(return_value=facts)
    monkeypatch.setattr(runtime_revision, "purchase_evidence", reader)

    async def edit(**changes):
        return await client.post(
            endpoint,
            headers={"Idempotency-Key": str(uuid4())},
            json={"revision": 1, "payload_hash": digest, "changes": changes},
        )

    assert (await edit(quantity="12")).status_code == 403
    assert (await edit(unit_price="1.00001")).status_code == 422
    assert (await edit(unit_price="0")).status_code == 422
    reader.assert_not_awaited()
    revised = await edit(unit_price="9.25")
    reader.assert_awaited_once()
    assert revised.status_code == 200
    card = revised.json()["interaction"]
    assert "4.0000 kg" in card["payload"]["summary"]
    assert card["editable_fields"] == {"unit_price": "9.25"}
    assert run.replenishment == {**original, "unit_price": "9.25"}
    assert card["payload"]["payload_hash"] == payload_hash(
        {**facts, "grant_version": owner.grant_version}
    )


@pytest.mark.asyncio
async def test_purchase_draft_preserves_material_and_limits_edits_to_existing_lines(
    db_session,
    revision_client,
):
    client, owner, grants = revision_client
    name = "procurement.create_purchase_draft"
    grants.tool_names = [name]
    run = await create_run(
        db_session,
        request=AgentChatRequest(message="模拟采购申请草稿"),
        user=owner,
        key=str(uuid4()),
        impersonated=False,
    )
    payload, pending = await prepare_business_write(
        db_session,
        AgentService(get_settings()),
        run,
        owner,
        ProposedWrite(
            operation=name,
            page_key="purchasing:request:request-office",
            arguments={
                "category": "office",
                "request_department": "模拟部门",
                "request_date": date.today().isoformat(),
                "items": [
                    {"product_name": "记录本", "quantity": 1, "unit_price": "1.25"},
                    {"product_name": "签字笔", "quantity": 2, "unit_price": "0.5"},
                ],
            },
        ),
    )
    await pause(
        db_session, run, "business_write", payload, expires_at=pending.expires_at
    )
    current = await current_interaction(db_session, run)
    endpoint = f"/runs/{run.id}/interactions/{current.id}/revisions"

    async def edit(path, value):
        return await client.post(
            endpoint,
            headers={"Idempotency-Key": str(uuid4())},
            json={
                "revision": 1,
                "payload_hash": payload["payload_hash"],
                "changes": {path: value},
            },
        )

    assert (await edit("items.2.quantity", "4")).status_code == 403
    assert (await edit("items.1.material_code", "other")).status_code == 403
    assert (await edit("items.0.unit_price", "0.12345")).status_code == 422
    assert (await edit("items.0.quantity", "-1")).status_code == 422
    assert (await edit("items.0.quantity", "1.00")).status_code == 422
    await db_session.refresh(pending)
    assert pending.status == "pending"
    response = await edit("items.1.quantity", "3.75")
    assert response.status_code == 200
    card = response.json()["interaction"]
    assert card["payload"]["arguments"]["items"][0] == payload["arguments"]["items"][0]
    assert card["payload"]["arguments"]["items"][1]["product_name"] == "签字笔"
    assert card["editable_fields"]["items.1.quantity"] == "3.7500"
    assert card["payload"]["arguments"]["items"][1]["quantity"] == "3.7500"
    assert pending.status == "cancelled"


def test_purchase_rows_are_addressed_individually_and_preview_tools_stay_locked():
    ensure_agent_tools_registered()
    run = SimpleNamespace(
        status="waiting_confirmation", impersonated=False, checkpoint={}
    )
    spec = tool_registry.require("procurement.create_purchase_draft")
    args = {
        "items": [
            {"quantity": "1.0000", "unit_price": "8", "material_code": "X"},
            {"quantity": "2.0000", "unit_price": "3"},
        ]
    }
    card = SimpleNamespace(
        kind="business_write",
        decision=None,
        expires_at=utcnow() + timedelta(minutes=1),
        payload={
            "operation": spec.name,
            "operation_version": spec.capability_version,
            "arguments": args,
        },
    )
    fields = runtime_revision.editable_fields(run, card)
    assert fields["items.1.quantity"] == "2.0000"
    assert "items.0.material_code" not in fields
    assert "items.2.quantity" not in fields
    changed = runtime_revision.apply_changes(args, {"items.1.quantity": "6.5"})
    assert changed["items"][1]["quantity"] == "6.5"
    assert (
        changed["items"][0] == args["items"][0]
        and args["items"][1]["quantity"] == "2.0000"
    )
    run.checkpoint = {"page_read_only": True}
    assert not runtime_revision.editable_fields(run, card)
    run.checkpoint = {}
    card.payload["operation"] = "agent.create_scheduled_reminder"
    card.payload["operation_version"] = "2.0"
    assert set(runtime_revision.editable_fields(run, card)) == {
        "title",
        "time",
        "repeat",
    }
    card.payload["dispatch_started"] = True
    assert not runtime_revision.editable_fields(run, card)
    card.payload.pop("dispatch_started")
    card.expires_at = utcnow()
    assert not runtime_revision.editable_fields(run, card)
    assert all(
        not t.runtime_editable
        for t in tool_registry.list()
        if t.runtime_preview or t.human_decision_required
    )
