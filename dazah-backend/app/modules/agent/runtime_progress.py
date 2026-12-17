"""Active runs and public progress for session history and streaming."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import ColumnElement, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.platform.identity.models import User

from .models import AgentMessage
from .runtime_models import BUSY, RuntimeEvent, RuntimeRun

PROGRESS_EVENT = "agent_progress"
ProgressStage = Literal["plan", "query", "result", "review"]
ProgressStatus = Literal["started", "completed", "failed"]

UNFINISHED_REASONS = {
    "completed": "步骤未完成",
    "failed": "任务结束，步骤未完成",
    "cancelled": "任务已取消，步骤未完成",
    "waiting_input": "任务已暂停，步骤未完成",
}


class AgentProgress(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_id: str = Field(min_length=1, max_length=80)
    stage: ProgressStage
    text: str = Field(min_length=1, max_length=400)
    occurred_at: datetime | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    status: ProgressStatus | None = Field(
        default=None, exclude_if=lambda value: value is None,
    )
    sequence: int | None = Field(
        default=None, ge=1, exclude_if=lambda value: value is None,
    )


class AgentRunProgress(BaseModel):
    run_id: UUID
    message_id: UUID
    steps: list[AgentProgress]


class AgentSessionRun(BaseModel):
    id: UUID
    message_id: UUID


def _session_run_scope(user: User, session_id: UUID) -> tuple[ColumnElement[bool], ...]:
    return (
        RuntimeRun.session_id == session_id,
        RuntimeRun.user_id == user.id,
        RuntimeRun.tenant_id == (user.tenant_key or "default"),
        RuntimeRun.is_deleted.is_(False),
        AgentMessage.session_id == session_id,
        AgentMessage.is_deleted.is_(False),
        AgentMessage.message_metadata.contains({"grant_version": user.grant_version}),
    )


async def get_session_active_run(
    db: AsyncSession, user: User, *, session_id: UUID,
) -> AgentSessionRun | None:
    row = (await db.execute(
        select(RuntimeRun.id, RuntimeRun.message_id)
        .join(AgentMessage, AgentMessage.id == RuntimeRun.message_id)
        .where(
            *_session_run_scope(user, session_id),
            RuntimeRun.status.in_(BUSY | {"waiting_approval"}),
        )
        .order_by(
            RuntimeRun.status.in_(BUSY).desc(),
            RuntimeRun.created_at.desc(),
            RuntimeRun.id.desc(),
        )
        .limit(1)
    )).first()
    return AgentSessionRun(id=row.id, message_id=row.message_id) if row else None


async def list_run_progress(
    db: AsyncSession, user: User, *, session_id: UUID, run_id: UUID | None = None,
) -> list[AgentRunProgress]:
    stmt = (
        select(
            RuntimeRun.id, RuntimeRun.message_id, RuntimeRun.status, RuntimeEvent.data,
        )
        .join(AgentMessage, AgentMessage.id == RuntimeRun.message_id)
        .join(RuntimeEvent, RuntimeEvent.run_id == RuntimeRun.id)
        .where(
            *_session_run_scope(user, session_id),
            RuntimeEvent.kind == PROGRESS_EVENT,
            RuntimeEvent.is_deleted.is_(False),
        )
        .order_by(RuntimeRun.created_at, RuntimeRun.id, RuntimeEvent.sequence)
    )
    if run_id is not None:
        stmt = stmt.where(RuntimeRun.id == run_id)
    grouped: dict[tuple[UUID, UUID], dict[str, AgentProgress]] = {}
    for progress_run, message, status, data in await db.execute(stmt):
        step = AgentProgress.model_validate(data)
        steps = grouped.setdefault((progress_run, message), {})
        if step.sequence is not None or step.step_id not in steps:
            if step.status == "started" and (reason := UNFINISHED_REASONS.get(status)):
                text = f"{step.text[:370].rstrip('。')}（{reason}）"
                step = step.model_copy(update={"text": text, "status": "failed"})
            steps[step.step_id] = step
    return [
        AgentRunProgress(
            run_id=progress_run, message_id=message, steps=list(steps.values()),
        )
        for (progress_run, message), steps in grouped.items()
    ]
