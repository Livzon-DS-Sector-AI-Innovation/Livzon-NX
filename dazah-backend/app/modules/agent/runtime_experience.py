"""Review and retrieve personal experience from the append-only Run ledger."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, JsonValue
from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.exceptions import AppException
from app.platform.identity.models import User

from .models import AgentMessage, AgentToolCatalog
from .runtime_models import RuntimeEvent, RuntimeRun
from .runtime_steering import STEERING_APPLIED
from .runtime_store import owned_run, record
from .tools import AgentToolSpec, tool_registry

PROPOSED = "experience_proposed"
APPROVED = "experience_approved"
WITHDRAWN = "experience_withdrawn"
REUSED = "experience_reused"
ExperienceStatus = Literal["pending", "approved", "withdrawn"]
STATES: dict[str, ExperienceStatus] = {
    PROPOSED: "pending", APPROVED: "approved", WITHDRAWN: "withdrawn",
}
MAX_STEPS = 3


class ExperienceStep(BaseModel):
    operation: str = Field(min_length=1, max_length=120)
    label: str = Field(min_length=1, max_length=256)


class ExperienceContent(BaseModel):
    grant_version: int = Field(ge=0)
    operations: list[str] = Field(min_length=1, max_length=MAX_STEPS)
    steps: list[ExperienceStep] = Field(min_length=1, max_length=MAX_STEPS)


class ExperienceOut(BaseModel):
    source_run_id: UUID
    owner_name: str
    status: ExperienceStatus
    revision: int
    updated_at: datetime
    steps: list[ExperienceStep]
    can_approve: bool
    can_withdraw: bool


class ExperiencePage(BaseModel):
    items: list[ExperienceOut]
    has_more: bool


class ExperienceProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_run_id: UUID


class ExperienceDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1)
    choice: Literal["approve", "withdraw"]


def query_tool(operation: str) -> AgentToolSpec | None:
    spec = tool_registry.get(operation)
    if spec and not (
        spec.write or spec.confirmation_required
        or spec.human_decision_required or spec.sensitive_action
    ):
        return spec
    return None


def _out(event: RuntimeEvent, owner_name: str, reviewer: bool) -> ExperienceOut:
    content = ExperienceContent.model_validate(event.data)
    state = STATES[event.kind]
    return ExperienceOut(
        source_run_id=event.run_id, owner_name=owner_name, status=state,
        revision=event.sequence, updated_at=event.created_at, steps=content.steps,
        can_approve=reviewer and state == "pending",
        can_withdraw=state != "withdrawn",
    )


def _history() -> Select[tuple[RuntimeEvent]]:
    return select(RuntimeEvent).where(
        RuntimeEvent.kind.in_(STATES),
        RuntimeEvent.is_deleted.is_(False),
    )


async def _latest(db: AsyncSession, run_id: UUID) -> RuntimeEvent | None:
    result = await db.scalars(
        _history().where(RuntimeEvent.run_id == run_id)
        .order_by(RuntimeEvent.sequence.desc()).limit(1)
    )
    return result.first()


def _visible_history(user: User, *, owner_only: bool) -> Select[tuple[RuntimeEvent]]:
    query = _history().join(RuntimeRun, RuntimeRun.id == RuntimeEvent.run_id).where(
        RuntimeRun.tenant_id == (user.tenant_key or "default"),
        RuntimeRun.status == "completed", RuntimeRun.is_deleted.is_(False),
        RuntimeRun.impersonated.is_(False),
    )
    return query.where(RuntimeRun.user_id == user.id) if owner_only else query


async def list_experiences(
    db: AsyncSession, user: User, *, offset: int, limit: int,
) -> ExperiencePage:
    latest = aliased(RuntimeEvent, _visible_history(
        user, owner_only=user.role != "admin",
    ).distinct(RuntimeEvent.run_id)
        .order_by(RuntimeEvent.run_id, RuntimeEvent.sequence.desc()).subquery())
    rows = (await db.execute(
        select(latest, User.name)
        .join(RuntimeRun, RuntimeRun.id == latest.run_id)
        .join(User, User.id == RuntimeRun.user_id)
        .order_by(latest.created_at.desc(), latest.run_id)
        .offset(offset).limit(limit + 1)
    )).all()
    return ExperiencePage(
        items=[_out(event, name, user.role == "admin") for event, name in rows[:limit]],
        has_more=len(rows) > limit,
    )


async def _extract(
    db: AsyncSession, run: RuntimeRun, version: int
) -> ExperienceContent:
    # A fresh aggregation after the last recovery establishes a successful read batch.
    boundary = select(func.coalesce(func.max(RuntimeEvent.sequence), 0)).where(
        RuntimeEvent.run_id == run.id,
        RuntimeEvent.kind.in_(("recovering", STEERING_APPLIED)),
    ).scalar_subquery()
    aggregated = await db.scalar(select(func.max(RuntimeEvent.sequence)).where(
        RuntimeEvent.run_id == run.id,
        RuntimeEvent.kind == "agent_aggregating",
        RuntimeEvent.sequence > boundary,
    ))
    steps: dict[str, ExperienceStep] = {}
    if aggregated is not None:
        events = await db.scalars(select(RuntimeEvent).where(
            RuntimeEvent.run_id == run.id, RuntimeEvent.kind == "tool_result",
            RuntimeEvent.sequence > boundary, RuntimeEvent.sequence < aggregated,
            RuntimeEvent.is_deleted.is_(False),
        ).order_by(RuntimeEvent.data["child_id"].as_string(), RuntimeEvent.sequence))
        for event in events:
            name = event.data.get("operation")
            spec = query_tool(name) if isinstance(name, str) else None
            if spec is not None:
                steps[spec.name] = ExperienceStep(
                    operation=spec.name, label=spec.summary,
                )
    if not 1 <= len(steps) <= MAX_STEPS:
        raise AppException(
            status_code=409, message="该任务没有可提取的已核验查询步骤",
            detail={"error_code": "AGENT_EXPERIENCE_NOT_ELIGIBLE"},
        )
    return ExperienceContent(
        grant_version=version, operations=list(steps), steps=list(steps.values()),
    )


async def _append(
    db: AsyncSession, run: RuntimeRun, kind: str, data: dict[str, JsonValue],
    actor: User,
) -> RuntimeEvent:
    event = record(db, run, kind, data, actor_id=actor.id)
    await db.flush()
    return event


async def propose_experience(
    db: AsyncSession, user: User, source_run_id: UUID,
) -> ExperienceOut:
    run = await owned_run(db, source_run_id, user, lock=True)
    if run.status != "completed" or run.impersonated or run.replenishment is not None:
        raise AppException(
            status_code=409, message="仅支持从已完成的只读查询任务提取经验",
            detail={"error_code": "AGENT_EXPERIENCE_NOT_ELIGIBLE"},
        )
    event = await _latest(db, run.id)
    if event is None:
        content = await _extract(db, run, user.grant_version)
        event = await _append(db, run, PROPOSED, content.model_dump(mode="json"), user)
    return _out(event, user.name, user.role == "admin")


async def decide_experience(
    db: AsyncSession, user: User, run_id: UUID, decision: ExperienceDecision,
) -> ExperienceOut:
    row = (await db.execute(
        select(
            RuntimeRun, User.name, User.grant_version, User.status, User.is_deleted,
            User.tenant_key,
        )
        .join(User, User.id == RuntimeRun.user_id)
        .where(
            RuntimeRun.id == run_id,
            RuntimeRun.tenant_id == (user.tenant_key or "default"),
            RuntimeRun.status == "completed", RuntimeRun.is_deleted.is_(False),
            RuntimeRun.impersonated.is_(False),
        )
        .with_for_update(of=RuntimeRun)
    )).one_or_none()
    if row is None or (row[0].user_id != user.id and user.role != "admin"):
        raise HTTPException(404, "经验不存在")
    run, owner_name, owner_version, owner_status, owner_deleted, owner_tenant = row
    if decision.choice == "approve" and user.role != "admin":
        raise HTTPException(403, "仅管理员可审核经验")
    event = await _latest(db, run.id)
    if event is None:
        raise HTTPException(404, "经验不存在")
    target = APPROVED if decision.choice == "approve" else WITHDRAWN
    if event.kind == target and event.created_by == user.id and (
        decision.revision in {event.sequence, event.sequence - 1}
    ):
        return _out(event, owner_name, user.role == "admin")
    if event.sequence != decision.revision or event.kind == WITHDRAWN or (
        target == APPROVED and event.kind != PROPOSED
    ):
        raise AppException(
            status_code=409, message="经验状态已变更，请刷新后重试",
            detail={"error_code": "AGENT_EXPERIENCE_REVISION"},
        )
    content = ExperienceContent.model_validate(event.data)
    if target == APPROVED and (
        owner_deleted or owner_status != "active"
        or content.grant_version != owner_version
        or (owner_tenant or "default") != run.tenant_id
        or any(query_tool(name) is None for name in content.operations)
    ):
        raise AppException(
            status_code=409, message="来源任务的授权或工具已变化",
            detail={"error_code": "AGENT_EXPERIENCE_NOT_ELIGIBLE"},
        )
    updated = await _append(db, run, target, event.data, user)
    return _out(updated, owner_name, user.role == "admin")


async def reuse_experience(
    db: AsyncSession,
    run: RuntimeRun,
    user: User,
    operations: set[str],
    allowed: set[str],
) -> list[dict[str, JsonValue]]:
    if run.impersonated or not operations or not operations <= allowed:
        return []
    if any(query_tool(name) is None for name in operations):
        return []
    latest = aliased(RuntimeEvent, _visible_history(user, owner_only=True)
        .where(RuntimeRun.id != run.id)
        .distinct(RuntimeEvent.run_id)
        .order_by(RuntimeEvent.run_id, RuntimeEvent.sequence.desc()).subquery())
    names = sorted(operations)
    source_id = await db.scalar(select(latest.run_id).where(
        latest.kind == APPROVED,
        latest.data["grant_version"].as_integer() == user.grant_version,
        latest.data["operations"].contains(names),
        latest.data["operations"].contained_by(names),
    ).order_by(latest.created_at.desc(), latest.run_id).limit(1))
    if source_id is None:
        return []
    source = await db.scalar(select(RuntimeRun).where(
        RuntimeRun.id == source_id, RuntimeRun.is_deleted.is_(False),
    ).with_for_update(skip_locked=True))
    if source is None or source.replenishment is not None:
        return []
    event = await _latest(db, source.id)
    if event is None or event.kind != APPROVED:
        return []
    content = ExperienceContent.model_validate(event.data)
    if (
        content.grant_version != user.grant_version
        or {step.operation for step in content.steps} != operations
    ):
        return []
    source_grant = await db.scalar(select(
        AgentMessage.message_metadata["grant_version"].as_integer()
    ).where(AgentMessage.id == source.message_id, AgentMessage.is_deleted.is_(False)))
    if source_grant != user.grant_version:
        return []
    enabled = await db.scalars(select(AgentToolCatalog.operation).where(
        AgentToolCatalog.operation.in_(operations),
        AgentToolCatalog.status == "active",
        AgentToolCatalog.admin_enabled.is_(True),
    ))
    if set(enabled) != operations:
        return []
    record(db, run, REUSED, {
        "source_run_id": str(source.id), "review_revision": event.sequence,
    })
    return [step.model_dump(mode="json") for step in content.steps]
