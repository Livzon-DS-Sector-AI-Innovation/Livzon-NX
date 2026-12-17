"""Transactional run, lease and human interaction operations."""

import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, JsonValue
from sqlalchemy import (
    Interval,
    String,
    case,
    cast,
    distinct,
    func,
    literal,
    or_,
    select,
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.config import get_settings
from app.core.exceptions import AppException
from app.platform.audit.models import AuditLog
from app.platform.identity.models import User

from .access_scope import AgentAccessScopeService
from .metric_access import message_metadata, permitted_metrics, visible_metrics
from .models import AgentConfirmation, AgentMessage, AgentSession, AgentToolCall
from .page_context import read_browser_snapshot
from .personal_memory import PersonalMemoryService, references
from .runtime_models import ACTIVE as ACTIVE
from .runtime_models import BUSY, RuntimeEvent, RuntimeInteraction, RuntimeRun
from .runtime_models import WAITING as WAITING
from .runtime_progress import AgentProgress
from .schemas import AgentChatRequest, PersonalContextIn
from .service import AgentService

TERMINAL = frozenset({"completed", "failed", "cancelled"})
LEASE = timedelta(seconds=30)
ACTIVE_RUN_PENALTY = timedelta(seconds=15)
RunStatus = Literal[
    "queued", "running", "recovering", "waiting_input", "waiting_confirmation",
    "waiting_approval", "completed", "failed", "cancelled",
]
SteeringStatus = Literal["unavailable", "available", "pending"]


class LeaseLostError(Exception):
    pass


class RunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    session_id: UUID
    status: str
    version: int
    sequence: int
    created_at: datetime
    updated_at: datetime
    result: dict[str, JsonValue] | None
    fault_code: str | None


class RunPage(BaseModel):
    items: list[RunOut]
    has_more: bool = False


class RunUsage(BaseModel):
    open_runs: int
    queued: int
    running: int
    recovery_due: int
    waiting_for_user: int
    waiting_approval: int
    failed_last_day: int


class RunLimits(BaseModel):
    open_runs: int
    concurrent_runs: int
    claims_per_run: int
    tool_calls_per_run: int
    execution_timeout_seconds: int


class RunOverview(BaseModel):
    usage: RunUsage
    limits: RunLimits


class RunHistoryEvent(BaseModel):
    sequence: int
    kind: str
    occurred_at: datetime
    fault_code: str | None = None


class InteractionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    revision: int
    kind: str
    expires_at: datetime
    payload: dict[str, JsonValue]
    editable_fields: dict[str, str] = Field(default_factory=dict)


class RunDetail(RunOut):
    interaction: InteractionOut | None = None
    claims: int
    tool_calls: int
    lease_until: datetime | None
    timeline: list[RunHistoryEvent]
    progress: list[AgentProgress] = Field(default_factory=list)
    steering_status: SteeringStatus = "unavailable"


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: int = Field(ge=1)
    choice: Literal["retry", "recheck", "cancel", "confirm"]
    payload_hash: str | None = Field(default=None, pattern="^[a-f0-9]{64}$")


def utcnow() -> datetime:
    return datetime.now(UTC)


def runtime_limits() -> RunLimits:
    settings = get_settings()
    return RunLimits(
        open_runs=settings.AGENT_RUNTIME_OPEN_RUN_LIMIT,
        concurrent_runs=settings.AGENT_RUNTIME_CONCURRENT_RUN_LIMIT,
        claims_per_run=settings.AGENT_RUNTIME_MAX_CLAIMS,
        tool_calls_per_run=settings.AGENT_RUNTIME_MAX_TOOL_CALLS,
        execution_timeout_seconds=settings.AGENT_RUNTIME_EXECUTION_TIMEOUT_SECONDS,
    )


async def runtime_usage(
    db: AsyncSession, tenant_id: str, user_id: UUID | None = None
) -> RunUsage:
    now = utcnow()
    running = RuntimeRun.status.in_(ACTIVE)
    count = func.count()
    query = select(
        count.filter(RuntimeRun.status.in_(BUSY)).label("open_runs"),
        count.filter(RuntimeRun.status == "queued").label("queued"),
        count.filter(running, RuntimeRun.lease_until > now).label("running"),
        count.filter(
            running,
            or_(RuntimeRun.lease_until.is_(None), RuntimeRun.lease_until <= now),
        ).label("recovery_due"),
        count.filter(RuntimeRun.status.in_(WAITING)).label("waiting_for_user"),
        count.filter(RuntimeRun.status == "waiting_approval").label("waiting_approval"),
        count.filter(
            RuntimeRun.status == "failed",
            RuntimeRun.updated_at >= now - timedelta(days=1),
        ).label("failed_last_day"),
    ).select_from(RuntimeRun).where(
        RuntimeRun.tenant_id == tenant_id,
        RuntimeRun.is_deleted.is_(False),
    )
    if user_id is not None:
        query = query.where(RuntimeRun.user_id == user_id)
    return RunUsage.model_validate((await db.execute(query)).mappings().one())


async def execution_metrics(
    db: AsyncSession, tenant_id: str
) -> dict[str, float | int | None]:
    """Rolling seven-day counts from tenant-scoped run and audit records."""
    since = datetime.now(UTC) - timedelta(days=7)
    cohort = (
        select(RuntimeRun.id, RuntimeRun.status, RuntimeRun.fault_code)
        .where(
            RuntimeRun.tenant_id == tenant_id,
            RuntimeRun.created_at >= since,
            RuntimeRun.is_deleted.is_(False),
            RuntimeRun.impersonated.is_(False),
        )
        .subquery()
    )
    counts = (
        await db.execute(
            select(
                func.count().label("started"),
                func.count().filter(cohort.c.status == "completed").label("completed"),
                func.count()
                .filter(cohort.c.status.in_(("completed", "failed", "cancelled")))
                .label("ended"),
            ).select_from(cohort)
        )
    ).one()
    recovery = (
        select(RuntimeEvent.id)
        .where(
            RuntimeEvent.run_id == cohort.c.id,
            RuntimeEvent.kind == "waiting_input",
            RuntimeEvent.data["kind"].as_string() == "recovery",
        )
        .exists()
    )
    handoffs = await db.scalar(
        select(func.count())
        .select_from(cohort)
        .where(
            or_(
                recovery,
                cohort.c.fault_code.in_(
                    ("business_result_unknown", "purchase_result_unknown")
                ),
            )
        )
    )
    failures = await db.scalar(
        select(func.count())
        .select_from(AgentToolCall)
        .join(
            cohort,
            cohort.c.id == AgentToolCall.correlation_id,
        )
        .where(AgentToolCall.status == "failed", AgentToolCall.is_deleted.is_(False))
    )
    confirmation_id = AuditLog.extra["confirmation_id"].as_string()
    writes = (
        await db.execute(
            select(
                func.count().label("total"),
                func.count(distinct(confirmation_id)).label("unique_ids"),
            )
            .select_from(AuditLog)
            .join(
                cohort,
                AuditLog.request_id == cast(cohort.c.id, String),
            )
            .where(
                AuditLog.action == "agent_tool_confirm",
                AuditLog.status_code == 200,
                confirmation_id.is_not(None),
            )
        )
    ).one()
    return {
        "completion_pct": round(100.0 * counts.completed / counts.ended, 1)
        if counts.ended
        else None,
        "handoff_pct": round(100.0 * (handoffs or 0) / counts.started, 1)
        if counts.started
        else None,
        "duplicate_successful_writes": writes.total - writes.unique_ids,
        "failed_tool_calls": failures or 0,
    }


def payload_hash(value: object) -> str:
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode()
    ).hexdigest()


def clear_page_context(run: RuntimeRun) -> None:
    if run.checkpoint and "page_context" in run.checkpoint:
        run.checkpoint = {
            key: value for key, value in run.checkpoint.items() if key != "page_context"
        }


def page_sharing_read_only(run: RuntimeRun) -> bool:
    checkpoint = run.checkpoint or {}
    return checkpoint.get("page_read_only") is True or "page_context" in checkpoint


def record(
    db: AsyncSession, run: RuntimeRun, kind: str, data: dict[str, JsonValue],
    *,
    occurred_at: datetime | None = None,
    actor_id: UUID | None = None,
) -> RuntimeEvent:
    run.sequence += 1
    event = RuntimeEvent(
        run_id=run.id, sequence=run.sequence, kind=kind, data=data, created_by=actor_id,
    )
    if occurred_at is not None:
        event.created_at = occurred_at
    db.add(event)
    return event


async def pause(
    db: AsyncSession, run: RuntimeRun, kind: str, payload: dict[str, JsonValue],
    *,
    expires_at: datetime | None = None,
) -> None:
    previous = await current_interaction(db, run)
    revision = previous.revision + 1 if previous else 1
    interaction = RuntimeInteraction(
        run_id=run.id, revision=revision, kind=kind,
        expires_at=expires_at or utcnow() + (
            timedelta(hours=24) if kind == "recovery" else timedelta(minutes=5)
        ),
        payload=payload,
    )
    db.add(interaction)
    await db.flush()
    run.status = (
        "waiting_confirmation" if kind in {"purchase", "business_write"}
        else "waiting_input"
    )
    record(
        db, run, run.status,
        {
            "interaction_id": str(interaction.id), "revision": revision, "kind": kind,
            **{key: value for key, value in payload.items() if key != "arguments"},
        },
    )


async def create_run(
    db: AsyncSession,
    *,
    request: AgentChatRequest,
    user: User,
    key: str,
    impersonated: bool,
    replenishment: dict[str, JsonValue] | None = None,
    personal_context: PersonalContextIn | None = None,
) -> RuntimeRun:
    if not request.message.strip():
        raise HTTPException(422, "请输入任务内容")
    raw_page_hint = request.context.get("page_context")
    # Any browser page context enrolls the turn in the server-side read-only mode.
    reference_id = personal_context.reference_message_id if personal_context else None
    if reference_id and impersonated:
        raise HTTPException(403, "模拟身份不能引用历史问题")
    read_only = isinstance(raw_page_hint, Mapping) or reference_id is not None
    if read_only and replenishment is not None:
        raise HTTPException(422, "共享页面时仅支持数据读取")
    await db.execute(select(User.id).where(User.id == user.id).with_for_update())
    await AgentAccessScopeService().get_current_scope(db, user=user)
    tenant = user.tenant_key or "default"
    snapshot = read_browser_snapshot(raw_page_hint)
    snapshot_data = (
        snapshot.model_dump(mode="json", exclude_none=True) if snapshot else None
    )
    # Only page identity and filters belong in conversation history.
    request_context = (
        {"page_context": {
            key: value for key, value in raw_page_hint.items() if key != "snapshot"
        }}
        if isinstance(raw_page_hint, Mapping)
        else {}
    )
    request = request.model_copy(update={"context": request_context})
    digest = payload_hash([
        request.model_dump(mode="json"), replenishment,
        *([snapshot_data] if snapshot_data is not None else []),
        *([personal_context.model_dump(mode="json")] if personal_context else []),
    ])
    previous = await db.scalar(
        select(RuntimeRun).where(
            RuntimeRun.tenant_id == tenant,
            RuntimeRun.user_id == user.id,
            RuntimeRun.request_key == key,
        )
    )
    if previous is not None:
        if previous.request_hash != digest or previous.impersonated != impersonated:
            raise HTTPException(409, "此请求标识已用于其他任务")
        await require_result_access(db, previous, user)
        return previous

    if reference_id and not await references(db, user, message_id=reference_id):
        raise HTTPException(409, "引用已失效，请重新选择历史问题")
    web_session = True
    if request.session_id is not None:
        # Serialize continuing a conversation with deletion from archived history.
        session = await db.get(
            AgentSession, request.session_id,
            with_for_update=True, populate_existing=True,
        )
        if session is None or session.is_deleted or session.user_id != user.id:
            raise HTTPException(404, "会话不存在")
        web_session = session.context.get("channel", "web") == "web"
        if not web_session and reference_id:
            raise HTTPException(403, "仅网页对话可引用历史问题")
        if await db.scalar(
            select(RuntimeRun.id)
            .where(RuntimeRun.session_id == session.id, RuntimeRun.status.in_(BUSY))
            .limit(1)
        ):
            raise HTTPException(409, "当前会话有未结束的任务")
    open_count = await db.scalar(
        select(func.count())
        .select_from(RuntimeRun)
        .where(
            RuntimeRun.tenant_id == tenant,
            RuntimeRun.user_id == user.id,
            RuntimeRun.status.in_(BUSY),
            RuntimeRun.is_deleted.is_(False),
        )
    )
    if open_count is not None and open_count >= runtime_limits().open_runs:
        raise AppException(
            status_code=429,
            message="活跃任务已达上限",
            detail={"error_code": "AGENT_OPEN_RUN_LIMIT"},
        )

    service = AgentService(get_settings())
    _, metadata, uploads = await service._prepare_attachments(request)
    session, _, message = await service._prepare_chat_context(
        db,
        request=request,
        current_user=user,
        attachment_metadata=metadata,
    )
    await service.attachment_service.persist(
        db,
        session_id=session.id,
        message_id=message.id,
        user_id=user.id,
        uploads=uploads,
    )
    checkpoint: dict[str, JsonValue] = (
        {"snapshots": {}, "writes": {}, "page_read_only": True} if read_only else {}
    )
    if reference_id:
        checkpoint["reference_message_id"] = str(reference_id)
    skip_memory = personal_context and personal_context.skip_memory
    if web_session and not (impersonated or replenishment is not None or skip_memory):
        memory = PersonalMemoryService(get_settings())
        if not (request.attachments or reference_id) and await memory.capture(
            db, user, request.message,
        ):
            checkpoint["memory_saved"] = True
        version = await memory.active_version(db, user)
        if version:
            checkpoint["personal_memory_version"] = version
    if resolved_page_hint := request.context.get("page_context"):
        checkpoint.update({
            "snapshots": {}, "writes": {},
            "page_context": {
                **resolved_page_hint,
                **({"snapshot": snapshot_data} if snapshot_data else {}),
            },
        })
    run = RuntimeRun(
        tenant_id=tenant,
        user_id=user.id,
        session_id=session.id,
        message_id=message.id,
        session_version=user.session_version,
        impersonated=impersonated,
        request_key=key,
        request_hash=digest,
        replenishment=replenishment,
        checkpoint=checkpoint,
        status="queued",
        sequence=0,
    )
    db.add(run)
    await db.flush()
    record(db, run, "accepted", {"session_id": str(session.id)})
    await db.flush()
    await db.refresh(run)
    return run


async def require_result_access(
    db: AsyncSession, run: RuntimeRun, user: User,
) -> None:
    metadata = message_metadata(run.result)
    allowed = await permitted_metrics(db, user, [metadata.get("query_sources")])
    if not visible_metrics(metadata, user, allowed):
        raise HTTPException(403, "指标授权已变化，请重新查询")


async def owned_run(
    db: AsyncSession, run_id: UUID, user: User, *, lock: bool = False
) -> RuntimeRun:
    await AgentAccessScopeService().get_current_scope(db, user=user)
    stmt = select(RuntimeRun).where(
        RuntimeRun.id == run_id,
        RuntimeRun.tenant_id == (user.tenant_key or "default"),
        RuntimeRun.user_id == user.id,
        RuntimeRun.is_deleted.is_(False),
    )
    run = await db.scalar(stmt.with_for_update() if lock else stmt)
    if run is None:
        raise HTTPException(404, "任务不存在")
    message = await db.get(AgentMessage, run.message_id)
    if (
        message is None
        or message.message_metadata.get("grant_version") != user.grant_version
    ):
        raise HTTPException(403, "任务的数据授权已变化，请重新发起")
    await require_result_access(db, run, user)
    return run


async def current_interaction(
    db: AsyncSession, run: RuntimeRun
) -> RuntimeInteraction | None:
    result = await db.scalars(
        select(RuntimeInteraction)
        .where(RuntimeInteraction.run_id == run.id)
        .order_by(RuntimeInteraction.revision.desc())
        .limit(1)
    )
    return result.first()


async def cancel_locked_run(
    db: AsyncSession, run: RuntimeRun, *, actor_id: UUID | None = None,
    reason: str | None = None,
) -> None:
    """Cancel a locked run and its pending tool confirmations in one transaction."""
    request = AgentConfirmation.request_payload
    await db.execute(
        update(AgentConfirmation).where(
            AgentConfirmation.user_id == run.user_id,
            AgentConfirmation.session_id == run.session_id,
            AgentConfirmation.status == "pending",
            AgentConfirmation.is_deleted.is_(False),
            request["trace_id"].as_string() == str(run.id),
            request["subject"]["tenant_id"].as_string() == run.tenant_id,
            request["execution_context"]["source"].as_string() == "runtime",
        ).values(status="cancelled", updated_by=actor_id)
    )
    run.status = "cancelled"
    clear_page_context(run)
    run.version += 1
    run.fence += 1
    run.lease_until = None
    record(
        db, run, "cancelled", {"reason": reason} if reason else {}, actor_id=actor_id,
    )


async def submit_decision(
    db: AsyncSession,
    run: RuntimeRun,
    interaction_id: UUID,
    decision: DecisionIn,
    key: str,
    *,
    actor_id: UUID,
) -> None:
    current = await current_interaction(db, run)
    if current is None or current.id != interaction_id:
        raise HTTPException(404, "交互不存在")
    if (
        current.revision != decision.revision
        or current.payload.get("payload_hash") != decision.payload_hash
    ):
        raise HTTPException(409, "交互内容已变更，请刷新任务")
    if current.decision_key == key and current.decision == decision.choice:
        return
    if (
        run.status not in WAITING
        or current.decision is not None
        or current.expires_at <= utcnow()
    ):
        raise HTTPException(409, "交互已处理或过期")
    allowed = (
        {"confirm", "cancel"}
        if current.kind in {"purchase", "business_write"} else {"retry", "cancel"}
    )
    if current.kind == "recovery" and current.payload.get("next_action") == "cancel":
        allowed = {"cancel"}
    elif current.kind == "recovery" and current.payload.get("next_action") == "recheck":
        allowed = {"recheck", "cancel"}
    if decision.choice not in allowed or (
        run.impersonated and decision.choice == "confirm"
    ):
        raise HTTPException(403, "当前身份不能执行此操作")
    if decision.choice != "cancel" and run.claims >= runtime_limits().claims_per_run:
        raise AppException(
            status_code=409,
            message="任务领取次数已达上限",
            detail={"error_code": "AGENT_CLAIM_LIMIT"},
        )
    current.decision = decision.choice
    current.decision_key = key
    if current.kind in {"recovery", "business_write"}:
        event_kind = (
            "recovery_decision" if current.kind == "recovery" else "business_decision"
        )
        record(
            db, run, event_kind,
            {
                "interaction_id": str(current.id),
                "revision": current.revision,
                "fault_id": current.payload.get("fault_id"),
                "decision": decision.choice,
            },
            actor_id=actor_id,
        )
    if decision.choice == "cancel":
        await cancel_locked_run(db, run, actor_id=actor_id)
    else:
        run.status = "queued"
        run.version += 1
        record(db, run, "queued", {})


async def claim(db: AsyncSession) -> tuple[UUID, int] | None:
    # Every slot ranks the queue after the previous claim commits.
    await db.execute(select(func.pg_advisory_xact_lock(
        func.hashtext("dazah.agent_runtime.claim")
    )))
    now = utcnow()
    limits = runtime_limits()
    claimable = RuntimeRun.is_deleted.is_(False) & or_(
        RuntimeRun.status == "queued",
        RuntimeRun.status.in_(ACTIVE)
        & or_(RuntimeRun.lease_until.is_(None), RuntimeRun.lease_until <= now),
    )
    ready_at = case(
        (
            RuntimeRun.status.in_(ACTIVE),
            func.coalesce(RuntimeRun.lease_until, RuntimeRun.updated_at),
        ),
        (RuntimeRun.claims > 0, RuntimeRun.updated_at),
        else_=RuntimeRun.created_at,
    )
    heads = (
        select(
            RuntimeRun.id.label("run_id"),
            RuntimeRun.tenant_id,
            RuntimeRun.user_id,
            ready_at.label("ready_at"),
        )
        .where(claimable)
        .distinct(RuntimeRun.tenant_id, RuntimeRun.user_id)
        .order_by(RuntimeRun.tenant_id, RuntimeRun.user_id, ready_at, RuntimeRun.id)
        .subquery()
    )
    live = (
        select(RuntimeRun.tenant_id, RuntimeRun.user_id, func.count().label("total"))
        .where(
            RuntimeRun.status.in_(ACTIVE),
            RuntimeRun.lease_until > now,
            RuntimeRun.is_deleted.is_(False),
        )
        .group_by(RuntimeRun.tenant_id, RuntimeRun.user_id)
        .subquery()
    )
    history = aliased(RuntimeRun)
    last_dispatch = (
        select(func.max(RuntimeEvent.created_at))
        .select_from(history)
        .join(RuntimeEvent, RuntimeEvent.run_id == history.id)
        .where(
            history.tenant_id == heads.c.tenant_id,
            history.user_id == heads.c.user_id,
            history.is_deleted.is_(False),
            RuntimeEvent.kind == "thinking",
            RuntimeEvent.created_at >= heads.c.ready_at,
        )
        .correlate(heads)
        .scalar_subquery()
    )
    active_count = func.coalesce(live.c.total, 0)
    # Each dispatch moves the owner behind older contenders. The active-slot
    # penalty is finite, so later arrivals cannot indefinitely pass old work.
    turn = func.coalesce(last_dispatch, heads.c.ready_at)
    score = turn + literal(ACTIVE_RUN_PENALTY, type_=Interval()) * active_count
    run = await db.scalar(
        select(RuntimeRun)
        .join(heads, heads.c.run_id == RuntimeRun.id)
        .join(User, User.id == heads.c.user_id)
        .outerjoin(
            live,
            (live.c.tenant_id == heads.c.tenant_id)
            & (live.c.user_id == heads.c.user_id),
        )
        .where(claimable, active_count < limits.concurrent_runs)
        .order_by(score, heads.c.ready_at, RuntimeRun.id)
        .with_for_update(of=RuntimeRun, skip_locked=True)
        .limit(1)
    )
    if run is None:
        return None
    now = utcnow()
    recovering = run.status in ACTIVE
    run.fence += 1
    run.version += 1
    if run.claims >= limits.claims_per_run:
        run.status = "failed"
        clear_page_context(run)
        run.fault_code = "recovery_budget_exhausted"
        run.lease_until = None
        record(db, run, "failed", {"fault_code": run.fault_code})
        return None
    run.claims += 1
    if not recovering:
        run.status = "running"
    run.lease_until = now + LEASE
    if recovering:
        record(db, run, "lease_recovered", {"claim": run.claims})
    record(db, run, "thinking", {}, occurred_at=now)
    return run.id, run.fence


async def locked_lease(db: AsyncSession, run_id: UUID, fence: int) -> RuntimeRun:
    run = await db.scalar(
        select(RuntimeRun).where(RuntimeRun.id == run_id).with_for_update()
    )
    if (
        run is None
        or run.status not in ACTIVE
        or run.fence != fence
        or run.lease_until is None
        or run.lease_until <= utcnow()
    ):
        raise LeaseLostError
    return run
