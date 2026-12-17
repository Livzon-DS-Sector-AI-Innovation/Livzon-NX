"""Authenticated Web Agent run and replay API."""

import asyncio
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, JsonValue
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import async_session_factory, get_db
from app.platform.identity.deps import RequiredUser
from app.platform.identity.models import User

from .access_scope import AgentAccessScopeService
from .metric_access import message_metadata, permitted_metrics, visible_metrics
from .models import AgentMessage
from .personal_memory import PersonalMemoryService, references, search_questions
from .runtime_experience import (
    ExperienceDecision,
    ExperienceOut,
    ExperiencePage,
    ExperienceProposal,
    decide_experience,
    list_experiences,
    propose_experience,
)
from .runtime_models import RuntimeEvent, RuntimeRun
from .runtime_progress import list_run_progress
from .runtime_purchase import ReplenishmentIn
from .runtime_revision import ConfirmationRevision, editable_fields, revise_confirmation
from .runtime_steering import (
    STEERING_EVENTS,
    STEERING_QUEUED,
    SteeringIn,
    latest_steering,
    steering_status,
    submit_steering,
)
from .runtime_store import (
    ACTIVE,
    TERMINAL,
    WAITING,
    DecisionIn,
    InteractionOut,
    RunDetail,
    RunHistoryEvent,
    RunOut,
    RunOverview,
    RunPage,
    RunStatus,
    cancel_locked_run,
    create_run,
    current_interaction,
    owned_run,
    runtime_limits,
    runtime_usage,
    submit_decision,
)
from .runtime_wakeup import wait_for_events, wake_worker
from .schemas import (
    AgentChatRequest,
    ConversationReference,
    MemorySearchIn,
    MemorySearchOut,
    PersonalContextIn,
    PersonalMemoryChange,
    PersonalMemoryOut,
)

router = APIRouter()
Database = Annotated[AsyncSession, Depends(get_db)]
IdempotencyKey = Annotated[
    str, Header(min_length=1, max_length=120, pattern=r"^[a-zA-Z0-9_.:-]+$")
]
STREAM_HEADERS = {"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"}
TIMELINE_KINDS = frozenset({
    "accepted", "queued", "thinking", "lease_recovered", "recovering", "waiting_input",
    "waiting_confirmation", "waiting_approval", "finished", "failed", "cancelled",
    "context_compacted", "experience_reused",
    "recovery_attempt", "recovery_verified", "recovery_failed", "recovery_decision",
    "business_dispatch", "business_decision", "confirmation_revised",
    *STEERING_EVENTS,
})


class EventOut(BaseModel):
    event_id: UUID
    run_id: UUID
    trace_id: UUID
    occurred_at: datetime
    schema_version: Literal["1"] = "1"
    sequence: int
    type: str
    data: dict[str, JsonValue]


class CreateRun(AgentChatRequest):
    model_config = ConfigDict(extra="forbid")

    replenishment: ReplenishmentIn | None = None
    personal_context: PersonalContextIn | None = None


def _require_personal_identity(request: Request) -> None:
    if getattr(request.state, "impersonation", None) is not None:
        raise HTTPException(403, "模拟身份不能使用个人记忆或跨会话引用")


@router.get("/memory/personal", response_model=PersonalMemoryOut)
async def personal_memory(
    request: Request, user: RequiredUser, db: Database,
) -> PersonalMemoryOut:
    _require_personal_identity(request)
    return await PersonalMemoryService(get_settings()).profile(db, user)


@router.post("/memory/personal", response_model=PersonalMemoryOut)
async def change_personal_memory(
    request: Request, user: RequiredUser, db: Database, payload: PersonalMemoryChange,
) -> PersonalMemoryOut:
    _require_personal_identity(request)
    return await PersonalMemoryService(get_settings()).change(db, user, payload)


@router.post("/memory/search", response_model=MemorySearchOut)
async def semantic_search(
    request: Request, user: RequiredUser, db: Database, payload: MemorySearchIn,
) -> MemorySearchOut:
    _require_personal_identity(request)
    await AgentAccessScopeService().get_current_scope(db, user=user)
    return await search_questions(db, user, payload.query)


@router.get(
    "/memory/references/{session_id}", response_model=list[ConversationReference],
)
async def conversation_references(
    session_id: UUID, request: Request, user: RequiredUser, db: Database,
) -> list[ConversationReference]:
    _require_personal_identity(request)
    await AgentAccessScopeService().get_current_scope(db, user=user)
    return await references(db, user, session_id=session_id)


def _require_direct_identity(request: Request) -> None:
    if getattr(request.state, "impersonation", None) is not None:
        raise HTTPException(403, "模拟身份不能访问经验审核")


@router.get("/experiences", response_model=ExperiencePage)
async def experience_list(
    request: Request,
    user: RequiredUser,
    db: Database,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> ExperiencePage:
    _require_direct_identity(request)
    return await list_experiences(db, user, offset=offset, limit=limit)


@router.post(
    "/experiences",
    response_model=ExperienceOut,
    responses={409: {"description": "AGENT_EXPERIENCE_NOT_ELIGIBLE"}},
)
async def experience_propose(
    payload: ExperienceProposal, request: Request, user: RequiredUser, db: Database,
) -> ExperienceOut:
    _require_direct_identity(request)
    response = await propose_experience(db, user, payload.source_run_id)
    await db.commit()
    return response


@router.post(
    "/experiences/{run_id}/decision",
    response_model=ExperienceOut,
    responses={409: {
        "description": "AGENT_EXPERIENCE_REVISION / AGENT_EXPERIENCE_NOT_ELIGIBLE",
    }},
)
async def experience_decide(
    run_id: UUID, payload: ExperienceDecision, request: Request,
    user: RequiredUser, db: Database,
) -> ExperienceOut:
    _require_direct_identity(request)
    response = await decide_experience(db, user, run_id, payload)
    await db.commit()
    return response


@router.post("/runs", status_code=202, response_model=RunOut)
async def enqueue(
    payload: CreateRun,
    request: Request,
    user: RequiredUser,
    db: Database,
    idempotency_key: IdempotencyKey,
) -> RuntimeRun:
    run = await create_run(
        db,
        request=AgentChatRequest.model_validate(
            payload.model_dump(exclude={"replenishment", "personal_context"})
        ),
        personal_context=payload.personal_context,
        user=user,
        key=idempotency_key,
        replenishment=payload.replenishment.model_dump(mode="json")
        if payload.replenishment
        else None,
        impersonated=getattr(request.state, "impersonation", None) is not None,
    )
    await db.commit()
    if run.status == "queued":
        await wake_worker()
    return run


@router.get("/runs", response_model=RunPage)
async def list_runs(
    user: RequiredUser,
    db: Database,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    status: RunStatus | None = None,
) -> RunPage:
    await AgentAccessScopeService().get_current_scope(db, user=user)
    query = (
        select(RuntimeRun)
        .join(AgentMessage, RuntimeRun.message_id == AgentMessage.id)
        .where(
            AgentMessage.message_metadata["grant_version"].as_integer()
            == user.grant_version,
            RuntimeRun.user_id == user.id,
            RuntimeRun.tenant_id == (user.tenant_key or "default"),
            RuntimeRun.is_deleted.is_(False),
        )
        .order_by(RuntimeRun.created_at.desc(), RuntimeRun.id.desc())
        .offset(offset)
        .limit(limit + 1)
    )
    if status is not None:
        query = query.where(RuntimeRun.status == status)
    rows = (await db.scalars(query)).all()
    allowed = await permitted_metrics(
        db, user, (message_metadata(r.result).get("query_sources") for r in rows)
    )
    return RunPage(
        items=[
            RunOut.model_validate(row) if visible_metrics(
                message_metadata(row.result), user, allowed,
            ) else RunOut.model_validate(row).model_copy(update={"result": None})
            for row in rows[:limit]
        ],
        has_more=len(rows) > limit,
    )


@router.get("/runs/overview", response_model=RunOverview)
async def get_run_overview(user: RequiredUser, db: Database) -> RunOverview:
    return RunOverview(
        usage=await runtime_usage(db, user.tenant_key or "default", user.id),
        limits=runtime_limits(),
    )


@router.get("/runs/{run_id}", response_model=RunDetail)
async def get_run(run_id: UUID, user: RequiredUser, db: Database) -> RunDetail:
    run = await owned_run(db, run_id, user)
    current = await current_interaction(db, run) if run.status in WAITING else None
    recent_events = (await db.scalars(
        select(RuntimeEvent)
        .where(RuntimeEvent.run_id == run.id, RuntimeEvent.kind.in_(TIMELINE_KINDS))
        .order_by(RuntimeEvent.sequence.desc())
        .limit(12)
    )).all()
    progress = await list_run_progress(
        db, user, session_id=run.session_id, run_id=run.id,
    )
    return RunDetail(
        **RunOut.model_validate(run).model_dump(),
        interaction=InteractionOut.model_validate(current).model_copy(update={
            "editable_fields": editable_fields(run, current),
        }) if current else None,
        claims=run.claims,
        tool_calls=run.tool_calls,
        lease_until=run.lease_until,
        progress=progress[0].steps if progress else [],
        steering_status=steering_status(run, await latest_steering(db, run)),
        timeline=[
            RunHistoryEvent(
                sequence=event.sequence,
                kind=event.kind,
                occurred_at=event.created_at,
                fault_code=code if isinstance(code := event.data.get("fault_code"), str)
                else None,
            )
            for event in recent_events
        ],
    )


@router.post(
    "/runs/{run_id}/steering", status_code=202, response_model=RunOut,
    responses={
        403: {"description": "任务身份授权已变化或当前使用模拟登录"},
        404: {"description": "任务不存在或不属于当前用户"},
        409: {
            "description": (
                "补充指令冲突。detail.error_code 为 AGENT_STEERING_KEY、"
                "AGENT_STEERING_UNAVAILABLE、AGENT_STEERING_VERSION "
                "或 AGENT_STEERING_PENDING"
            ),
        },
    },
)
async def steer_run(
    run_id: UUID, instruction: SteeringIn, request: Request, user: RequiredUser,
    db: Database, idempotency_key: IdempotencyKey,
) -> RuntimeRun:
    run = await owned_run(db, run_id, user, lock=True)
    if user.session_version != run.session_version:
        raise HTTPException(403, "任务的身份授权已变化，请重新发起")
    if run.impersonated or getattr(request.state, "impersonation", None) is not None:
        raise HTTPException(403, "模拟身份不能提交补充指令")
    await submit_steering(db, run, instruction, idempotency_key)
    await db.flush()
    await db.refresh(run)
    await db.commit()
    return run


@router.post("/runs/{run_id}/cancel", response_model=RunOut)
async def cancel_run(
    run_id: UUID, request: Request, user: RequiredUser, db: Database
) -> RuntimeRun:
    run = await owned_run(db, run_id, user, lock=True)
    impersonation = getattr(request.state, "impersonation", None)
    if impersonation is not None and not run.impersonated:
        raise HTTPException(403, "模拟登录不能修改此任务")
    if run.status not in TERMINAL:
        if run.status not in {
            "queued",
            "running",
            "recovering",
            "waiting_input",
            "waiting_confirmation",
        }:
            raise HTTPException(409, "任务正在执行，暂时不能取消")
        await cancel_locked_run(
            db, run,
            actor_id=impersonation.administrator_id if impersonation else user.id,
        )
        await db.flush()
        await db.refresh(run)
    return run


@router.post(
    "/runs/{run_id}/interactions/{interaction_id}/revisions", response_model=RunDetail,
    responses={403: {"description": "不能修改此确认或字段"},
               409: {"description": "预览已变化、已处理或过期"}},
)
async def revise(
    run_id: UUID, interaction_id: UUID, revision: ConfirmationRevision,
    request: Request, user: RequiredUser, db: Database, idempotency_key: IdempotencyKey,
) -> RunDetail:
    run = await owned_run(db, run_id, user, lock=True)
    if (
        user.session_version != run.session_version
        or getattr(request.state, "impersonation", None) is not None
    ):
        raise HTTPException(403, "当前身份不能修改确认参数")
    await revise_confirmation(db, run, user, interaction_id, revision, idempotency_key)
    await db.flush()
    await db.refresh(run)
    return await get_run(run_id, user, db)


@router.post(
    "/runs/{run_id}/interactions/{interaction_id}/decisions", response_model=RunOut
)
async def decide(
    run_id: UUID,
    interaction_id: UUID,
    decision: DecisionIn,
    request: Request,
    user: RequiredUser,
    db: Database,
    idempotency_key: IdempotencyKey,
) -> RuntimeRun:
    run = await owned_run(db, run_id, user, lock=True)
    if user.session_version != run.session_version:
        raise HTTPException(403, "任务的身份授权已变化，请重新发起")
    impersonation = getattr(request.state, "impersonation", None)
    if impersonation is not None and not run.impersonated:
        raise HTTPException(403, "模拟登录不能修改此任务")
    await submit_decision(
        db, run, interaction_id, decision, idempotency_key,
        actor_id=impersonation.administrator_id if impersonation else user.id,
    )
    await db.flush()
    await db.refresh(run)
    if run.status == "queued":
        await db.commit()
        await wake_worker()
    return run


def frame(sequence: int, event: str, payload: BaseModel) -> str:
    return f"id: {sequence}\nevent: {event}\ndata: {payload.model_dump_json()}\n\n"


@router.get(
    "/runs/{run_id}/events",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def events(
    run_id: UUID,
    request: Request,
    db: Database,
    user: RequiredUser,
    last_event_id: Annotated[int, Header(ge=0)] = 0,
) -> StreamingResponse:
    run = await owned_run(db, run_id, user)
    user_id, session_version, tenant = user.id, user.session_version, run.tenant_id
    await db.commit()

    async def stream() -> AsyncIterator[str]:
        cursor = last_event_id
        empty_polls = 0
        last_output = asyncio.get_running_loop().time()
        while not await request.is_disconnected():
            frames: list[str] = []
            async with async_session_factory() as session:
                active = await session.get(User, user_id)
                if (
                    active is None
                    or active.is_deleted
                    or active.status != "active"
                    or active.session_version != session_version
                    or (active.tenant_key or "default") != tenant
                ):
                    return
                try:
                    current = await owned_run(session, run_id, active)
                except HTTPException:
                    return
                first = await session.scalar(
                    select(RuntimeEvent.sequence)
                    .where(RuntimeEvent.run_id == run_id)
                    .order_by(RuntimeEvent.sequence)
                    .limit(1)
                )
                if cursor > current.sequence or (
                    first is not None and cursor < first - 1
                ):
                    cursor = current.sequence
                    frames.append(
                        frame(cursor, "snapshot", RunOut.model_validate(current))
                    )
                rows = list(
                    await session.scalars(
                        select(RuntimeEvent)
                        .where(
                            RuntimeEvent.run_id == run_id,
                            RuntimeEvent.sequence > cursor,
                        )
                        .order_by(RuntimeEvent.sequence)
                        .limit(100)
                    )
                )
                for row in rows:
                    cursor = row.sequence
                    frames.append(
                        frame(
                            cursor,
                            row.kind,
                            EventOut(
                                event_id=row.id,
                                run_id=run_id,
                                trace_id=run_id,
                                occurred_at=row.created_at,
                                sequence=row.sequence,
                                type=row.kind,
                                data={"version": row.data.get("version")}
                                if row.kind == STEERING_QUEUED else row.data,
                            ),
                        )
                    )
                finished = (
                    current.status in (TERMINAL | WAITING | {"waiting_approval"})
                    and cursor >= current.sequence
                )
                base_delay = 0.25 if current.status in ACTIVE else 1.0
            for event in frames:
                yield event
            if finished:
                return
            now = asyncio.get_running_loop().time()
            if frames:
                last_output = now
            elif now - last_output >= 15:
                yield ": heartbeat\n\n"
                last_output = now
            if len(rows) < 100:
                if frames:
                    empty_polls = 0
                await wait_for_events(run_id, min(2.0, base_delay * 2**empty_polls))
                if not frames:
                    empty_polls = min(3, empty_polls + 1)

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers=STREAM_HEADERS
    )
