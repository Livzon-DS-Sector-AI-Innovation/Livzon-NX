import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core import database, maintenance
from app.core.database import MaintenanceSession, get_db
from app.core.llm.exceptions import LLMConfigError, LLMProviderError
from app.modules.agent import runtime_api, runtime_checkpoint, runtime_wakeup, worker
from app.modules.agent.access_scope import AgentAccessScopeService
from app.modules.agent.models import (
    AgentConfirmation,
    AgentMessage,
    AgentSession,
    AgentToolCall,
)
from app.modules.agent.runtime_models import (
    RuntimeEvent,
    RuntimeInteraction,
    RuntimeRun,
)
from app.modules.agent.runtime_store import LeaseLostError, claim, locked_lease, utcnow
from app.modules.production.models import ProductionPlan
from app.platform.audit.models import AuditLog
from app.platform.identity.deps import require_current_user
from app.platform.identity.models import User


@pytest.mark.asyncio
async def test_runtime_web_replays_and_resumes_owned_run(
    mirror_session_factory, monkeypatch
):
    factory = mirror_session_factory
    owner_id, other_id = uuid4(), uuid4()
    actor = owner_id
    async with factory.begin() as db:
        db.add_all(
            [
                User(id=owner_id, name="Runtime owner"),
                User(id=other_id, name="Runtime other"),
            ]
        )

    async def request_db():
        async with factory() as db:
            yield db
            await db.commit()

    async def request_user():
        async with factory() as db:
            return await db.get(User, actor)

    async def scope(*args, **kwargs):
        return SimpleNamespace(tool_names=[])

    async def view(*args, **kwargs):
        return type("EmptyView", (), {"tools": []})()

    async def fail_model(*args, **kwargs):
        raise LLMConfigError("Fake model unavailable")

    async def plan(*args, **kwargs):
        model = kwargs["model_selection"]
        assert model.model_name == "task-planner"
        assert model.should_redact and not model.internal_only
        await model.on_selected(model.model_name)
        return {"calls": []}

    first_text_published = asyncio.Event()
    allow_completion = asyncio.Event()

    async def answer(*args, **kwargs):
        assert kwargs["require_complete"] is True
        model = kwargs["model_selection"]
        assert model.should_redact and not model.internal_only
        await model.on_selected(model.model_name or "platform-default")
        if model.model_name == "missing-model":
            raise LLMProviderError("fake gateway rejects primary", status_code=404)
        yield {"type": "reasoning", "text": "private reasoning"}
        yield {"type": "content", "text": "采购流程"}
        first_text_published.set()
        await allow_completion.wait()
        yield {"type": "content", "text": "回复"}

    def unavailable_redis(*args, **kwargs):
        raise RedisConnectionError("isolated test failure")

    monkeypatch.setattr(runtime_wakeup.redis_client, "pipeline", unavailable_redis)
    monkeypatch.setattr(runtime_wakeup.redis_client, "publish", unavailable_redis)
    monkeypatch.setattr(runtime_wakeup.redis_client, "pubsub", unavailable_redis)
    monkeypatch.setattr(database, "admit_activity", AsyncMock(return_value="test-run"))
    monkeypatch.setattr(maintenance, "finish_activity", AsyncMock())
    monkeypatch.setattr(AgentAccessScopeService, "get_current_scope", scope)
    monkeypatch.setattr(worker.AgentCapabilityViewService, "view", view)
    monkeypatch.setattr(
        worker, "llm_client", SimpleNamespace(chat_json=fail_model, stream_chat=answer)
    )
    execute_real_tool = worker.AgentService.execute_tool
    demo_product = f"runtime-demo-{owner_id}"
    worker_factory = async_sessionmaker(
        bind=factory.kw["bind"], class_=MaintenanceSession, expire_on_commit=False
    )
    monkeypatch.setattr(runtime_api, "async_session_factory", factory)
    for module in (worker, runtime_checkpoint):
        monkeypatch.setattr(module, "async_session_factory", worker_factory)
    app = FastAPI()
    app.include_router(runtime_api.router)
    app.dependency_overrides.update(
        {get_db: request_db, require_current_user: request_user}
    )
    key = str(uuid4())
    run_id = None

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            payload = {"message": "查看采购流程"}
            headers = {"Idempotency-Key": key}
            first = await client.post("/runs", json=payload, headers=headers)
            assert first.status_code == 202, first.text
            run_id = first.json()["id"]
            own_overview = (await client.get("/runs/overview")).json()
            assert own_overview["usage"]["open_runs"] == 1
            assert own_overview["usage"]["queued"] == 1
            assert own_overview["limits"]["open_runs"] >= 1
            listed = (await client.get("/runs?status=queued&limit=1")).json()
            assert [run["id"] for run in listed["items"]] == [run_id]
            assert listed["has_more"] is False
            repeat = await client.post("/runs", json=payload, headers=headers)
            assert repeat.status_code == 202
            assert repeat.json()["id"] == run_id
            conflict = await client.post(
                "/runs", json={"message": "修改任务"}, headers=headers
            )
            assert conflict.status_code == 409
            actor = other_id
            peer_usage = (await client.get("/runs/overview")).json()["usage"]
            assert peer_usage["open_runs"] == 0
            assert (await client.get(f"/runs/{run_id}")).status_code == 404
            assert (await client.get(f"/runs/{run_id}/events")).status_code == 404
            actor = owner_id

            async with factory.begin() as db:
                lost_claim = await claim(db)
            assert lost_claim is not None and str(lost_claim[0]) == run_id
            async with factory.begin() as db:
                lost_run = await locked_lease(db, *lost_claim)
                lost_run.lease_until = utcnow() - timedelta(seconds=1)
            lost_usage = (await client.get("/runs/overview")).json()["usage"]
            assert lost_usage["recovery_due"] == 1
            async with factory.begin() as db:
                first_claim = await claim(db)
            assert first_claim is not None and first_claim[1] > lost_claim[1]
            async with factory() as db:
                with pytest.raises(LeaseLostError):
                    await locked_lease(db, *lost_claim)
            await asyncio.wait_for(worker.Work(*first_claim).run(), timeout=10)
            pending = await client.get(f"/runs/{run_id}")
            assert pending.status_code == 200
            assert pending.json()["status"] == "waiting_input"
            assert pending.json()["fault_code"] == "model_unconfigured"
            assert pending.json()["claims"] == 2
            assert "lease_recovered" in {
                event["kind"] for event in pending.json()["timeline"]
            }
            interaction = pending.json()["interaction"]
            assert interaction["payload"]["fault_id"]
            assert interaction["payload"]["next_action"] == "retry"
            assert interaction["payload"]["automatic_attempts"] == 0
            endpoint = f"/runs/{run_id}/interactions/{interaction['id']}/decisions"
            malformed = await client.post(
                endpoint,
                json={
                    "revision": interaction["revision"] + 1,
                    "choice": "retry",
                },
                headers={"Idempotency-Key": str(uuid4())},
            )
            assert malformed.status_code == 409
            resumed = await client.post(
                endpoint,
                json={
                    "revision": interaction["revision"],
                    "choice": "retry",
                },
                headers={"Idempotency-Key": str(uuid4())},
            )
            assert resumed.status_code == 200
            assert resumed.json()["status"] == "queued"

            async with factory.begin() as db:
                second_claim = await claim(db)
            assert second_claim is not None and second_claim[1] > first_claim[1]
            async with factory() as db:
                with pytest.raises(LeaseLostError):
                    await locked_lease(db, *first_claim)
            monkeypatch.setattr(worker.llm_client, "chat_json", plan)
            monkeypatch.setattr(worker.get_settings(), "AGENT_RUNTIME_MODEL_ROUTES", {
                "planner": ["task-planner"],
                "reply": ["missing-model", None],
            })
            async with asyncio.TaskGroup() as tasks:
                active = tasks.create_task(
                    asyncio.wait_for(worker.Work(*second_claim).run(), timeout=10)
                )
                await asyncio.wait_for(first_text_published.wait(), timeout=5)
                try:
                    in_progress = (await client.get(f"/runs/{run_id}")).json()
                    assert in_progress["status"] == "running"
                    assert in_progress["result"] is None
                    progress = {
                        step["step_id"]: step["status"]
                        for step in in_progress["progress"]
                    }
                    assert progress == {
                        "access": "completed", "plan": "completed", "reply": "started",
                    }
                    assert list(progress) == ["access", "plan", "reply"]
                    async with factory() as db:
                        deltas = (await db.scalars(
                            select(RuntimeEvent.data)
                            .where(RuntimeEvent.run_id == second_claim[0])
                            .where(RuntimeEvent.kind == "text_delta")
                            .order_by(RuntimeEvent.sequence)
                        )).all()
                        assert deltas == [{"text": "采购流程"}]
                finally:
                    allow_completion.set()
                await active
            complete = await client.get(f"/runs/{run_id}")
            assert complete.status_code == 200
            assert complete.json()["status"] == "completed"
            assert complete.json()["progress"][-1]["step_id"] == "reply"
            assert complete.json()["progress"][-1]["status"] == "completed"
            assert complete.json()["result"]["message"]["content"] == "采购流程回复"
            assert {item["kind"] for item in complete.json()["timeline"]} >= {
                "lease_recovered", "recovering", "recovery_decision",
                "recovery_verified", "finished",
            }
            assert all("data" not in item for item in complete.json()["timeline"])
            cursor = pending.json()["sequence"]
            stream = await client.get(
                f"/runs/{run_id}/events", headers={"Last-Event-ID": str(cursor)}
            )
            assert stream.status_code == 200
            assert stream.text.count("event: model_attempt") == 3
            assert stream.text.count("event: model_fallback") == 1
            assert '"model":"platform-default"' in stream.text
            assert stream.text.index("event: model_fallback") < stream.text.index(
                "event: text_delta"
            )
            assert stream.text.count("event: text_delta") == 2
            assert stream.text.index("event: text_delta") < stream.text.index(
                "event: finished"
            )
            assert "private reasoning" not in stream.text
            assert "event: finished" in stream.text
            assert "event: accepted" not in stream.text

            receipt_id = str(uuid4())
            async with factory.begin() as db:
                row = await db.get(RuntimeRun, first_claim[0])
                row.status = "waiting_approval"
                row.result = {
                    "purchase_request_id": receipt_id,
                    "purchase_status": "pending_department_head",
                }
            receipt = SimpleNamespace(
                ok=True, data={"id": str(uuid4()), "status": "approved"}
            )
            mock_receipt = AsyncMock(return_value=receipt)
            monkeypatch.setattr(worker.AgentService, "execute_tool", mock_receipt)
            await worker.reconcile_approvals()
            pending_approval = await client.get(f"/runs/{run_id}")
            assert pending_approval.json()["status"] == "waiting_approval"
            receipt.data["id"] = receipt_id
            await worker.reconcile_approvals()
            approved = await client.get(f"/runs/{run_id}")
            assert approved.json()["status"] == "completed"
            assert approved.json()["result"]["purchase_request_id"] == receipt_id
            assert approved.json()["result"]["purchase_status"] == "approved"

            monkeypatch.setattr(
                type(worker.get_settings()), "agent_procurement_write_enabled",
                property(lambda _: True),
            )
            evidence = {
                "material_name": "测试物料", "material_code": "M-1",
                "available": "1", "safety": "5", "in_transit": "0",
                "open_requested": "0", "quantity": "4.0000",
                "unit": "kg", "department": "测试部门", "unit_price": "10",
            }
            monkeypatch.setattr(
                worker, "purchase_evidence", AsyncMock(return_value=evidence)
            )
            submit_purchase = AsyncMock(side_effect=TimeoutError)
            monkeypatch.setattr(worker, "commit_purchase", submit_purchase)
            mock_receipt.reset_mock()
            purchase = await client.post(
                "/runs", headers={"Idempotency-Key": str(uuid4())}, json={
                    "message": "核对测试补货",
                    "replenishment": {
                        "strategy": "conservative", "material_code": "M-1",
                        "department": "测试部门", "unit_price": "10",
                    },
                },
            )
            assert purchase.status_code == 202
            purchase_url = f"/runs/{purchase.json()['id']}"

            async def process_purchase():
                async with factory.begin() as db:
                    claimed = await claim(db)
                assert claimed and str(claimed[0]) == purchase.json()["id"]
                await asyncio.wait_for(worker.Work(*claimed).run(), timeout=10)
                return (await client.get(purchase_url)).json()

            async def decide_purchase(item, choice, key=None):
                return await client.post(
                    f"{purchase_url}/interactions/{item['id']}/decisions",
                    json={
                        "revision": item["revision"], "choice": choice,
                        "payload_hash": item["payload"].get("payload_hash"),
                    },
                    headers={"Idempotency-Key": key or str(uuid4())},
                )

            draft = (await process_purchase())["interaction"]
            assert draft["kind"] == "purchase"
            assert (await decide_purchase(draft, "confirm")).status_code == 200
            unresolved = await process_purchase()
            assert unresolved["status"] == "waiting_input"
            details = unresolved["interaction"]["payload"]
            assert details["next_action"] == "recheck"
            assert details["operation_id"] == draft["id"]
            assert details["side_effect"] == "unknown"
            assert details["budget_exhausted"] is True
            assert mock_receipt.await_count == details["automatic_attempts"] == 3
            assert all(
                call.kwargs["request"].params == {"request_id": draft["id"]}
                for call in mock_receipt.await_args_list
            )
            submit_purchase.assert_awaited_once()
            recovery = unresolved["interaction"]
            assert (await decide_purchase(recovery, "retry")).status_code == 403
            assert (await decide_purchase(draft, "confirm")).status_code == 404
            receipt.data.update(id=draft["id"], status="pending_department_head")
            key = str(uuid4())
            assert (await decide_purchase(recovery, "recheck", key)).status_code == 200
            assert (await decide_purchase(recovery, "recheck", key)).status_code == 200
            reconciled = await process_purchase()
            assert reconciled["status"] == "waiting_approval"
            assert reconciled["result"]["purchase_request_id"] == draft["id"]
            assert any(
                event["kind"] == "recovery_verified" for event in reconciled["timeline"]
            )
            submit_purchase.assert_awaited_once()

            operation = "production.create_plan"
            async with factory.begin() as db:
                owner = await db.get(User, owner_id)
                owner.role = "admin"
            monkeypatch.setattr(worker.AgentService, "execute_tool", execute_real_tool)
            monkeypatch.setattr(AgentAccessScopeService, "get_current_scope", AsyncMock(
                return_value=SimpleNamespace(tool_names=[operation])
            ))
            monkeypatch.setattr(worker.AgentCapabilityViewService, "view", AsyncMock(
                return_value=SimpleNamespace(tools=[SimpleNamespace(
                    state="available", operation=operation, summary="登记计划",
                    page_keys=["production:plan:scheduling"],
                )]),
            ))
            monkeypatch.setattr(worker.llm_client, "chat_json", AsyncMock(return_value={
                "calls": [],
                "write": {
                    "operation": operation, "page_key": "production:plan:scheduling",
                    "arguments": {
                        "workshop": "模拟车间", "product_name": demo_product,
                        "plan_date": "2026-11-26",
                    },
                },
            }))
            business = await client.post(
                "/runs", headers={"Idempotency-Key": str(uuid4())},
                json={"message": "创建模拟生产计划"},
            )
            assert business.status_code == 202
            business_url = f"/runs/{business.json()['id']}"
            async with factory.begin() as db:
                business_claim = await claim(db)
            assert business_claim and str(business_claim[0]) == business.json()["id"]
            await asyncio.wait_for(worker.Work(*business_claim).run(), timeout=10)
            detail = (await client.get(business_url)).json()
            assert detail["status"] == "waiting_confirmation"
            preview = detail["interaction"]
            assert preview["kind"] == "business_write"
            assert preview["payload"]["arguments"]["product_name"] == demo_product
            stream = await client.get(f"{business_url}/events")
            assert '"arguments"' not in stream.text
            product_query = select(ProductionPlan.id).where(
                ProductionPlan.product_name == demo_product
            )
            async with factory() as db:
                assert await db.scalar(product_query) is None
            confirm_url = f"{business_url}/interactions/{preview['id']}/decisions"
            decision = {
                "revision": preview["revision"], "choice": "confirm",
                "payload_hash": preview["payload"]["payload_hash"],
            }
            for _ in range(2):
                answer_response = await client.post(
                    confirm_url, json=decision,
                    headers={"Idempotency-Key": "write-once"},
                )
                assert answer_response.status_code == 200
            async with factory.begin() as db:
                confirm_claim = await claim(db)
            assert confirm_claim and confirm_claim[0] == business_claim[0]
            await asyncio.wait_for(worker.Work(*confirm_claim).run(), timeout=10)
            finished = (await client.get(business_url)).json()
            assert finished["status"] == "completed"
            async with factory() as db:
                ids = list(await db.scalars(product_query))
                assert [str(item) for item in ids] == [
                    finished["result"]["business"]["record_id"],
                ]
    finally:
        async with factory.begin() as db:
            await db.execute(delete(ProductionPlan).where(
                ProductionPlan.product_name == demo_product
            ))
            sessions = select(AgentSession.id).where(AgentSession.user_id == owner_id)
            runs = select(RuntimeRun.id).where(RuntimeRun.user_id == owner_id)
            await db.execute(delete(RuntimeEvent).where(RuntimeEvent.run_id.in_(runs)))
            await db.execute(
                delete(RuntimeInteraction).where(RuntimeInteraction.run_id.in_(runs))
            )
            await db.execute(delete(RuntimeRun).where(RuntimeRun.user_id == owner_id))
            await db.execute(
                delete(AgentMessage).where(AgentMessage.session_id.in_(sessions))
            )
            await db.execute(
                delete(AgentConfirmation).where(AgentConfirmation.session_id.in_(sessions))
            )
            await db.execute(
                delete(AgentToolCall).where(AgentToolCall.session_id.in_(sessions))
            )
            await db.execute(
                delete(AgentSession).where(AgentSession.user_id == owner_id)
            )
            await db.execute(delete(AuditLog).where(AuditLog.user_id == owner_id))
            await db.execute(delete(User).where(User.id.in_([owner_id, other_id])))
