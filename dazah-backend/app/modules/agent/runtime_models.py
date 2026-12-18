"""Authoritative Web Agent run state and replayable events."""

from datetime import datetime
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.base_model import BaseModel

WAITING = frozenset({"waiting_input", "waiting_confirmation"})
ACTIVE = frozenset({"running", "recovering"})
BUSY = frozenset({"queued", *ACTIVE, *WAITING})


class RuntimeRun(BaseModel):
    __tablename__ = "agent_runtime_runs"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "user_id", "request_key", name="uq_agent_runtime_request"
        ),
        Index("ix_agent_runtime_claim", "status", "lease_until", "created_at"),
        Index("ix_agent_runtime_session", "session_id", "status"),
        {"schema": "core"},
    )

    tenant_id: Mapped[str] = mapped_column(String(128))
    user_id: Mapped[UUID] = mapped_column(index=True)
    session_id: Mapped[UUID] = mapped_column(ForeignKey("core.agent_sessions.id"))
    message_id: Mapped[UUID]
    session_version: Mapped[int]
    impersonated: Mapped[bool] = mapped_column(default=False)
    request_key: Mapped[str] = mapped_column(String(120))
    replenishment: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    request_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), default="queued")
    version: Mapped[int] = mapped_column(default=0)
    fence: Mapped[int] = mapped_column(default=0)
    sequence: Mapped[int] = mapped_column(default=0)
    claims: Mapped[int] = mapped_column(default=0)
    tool_calls: Mapped[int] = mapped_column(default=0)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    fault_code: Mapped[str | None] = mapped_column(String(80))
    checkpoint: Mapped[dict[str, JsonValue]] = mapped_column(JSONB, default=dict)


class RuntimeEvent(BaseModel):
    __tablename__ = "agent_runtime_events"
    __table_args__ = (
        UniqueConstraint("run_id", "sequence", name="uq_agent_runtime_event_sequence"),
        {"schema": "core"},
    )

    run_id: Mapped[UUID] = mapped_column(ForeignKey("core.agent_runtime_runs.id"))
    sequence: Mapped[int]
    kind: Mapped[str] = mapped_column(String(32))
    data: Mapped[dict[str, JsonValue]] = mapped_column(JSONB, default=dict)


class RuntimeInteraction(BaseModel):
    __tablename__ = "agent_runtime_interactions"
    __table_args__ = (
        UniqueConstraint(
            "run_id", "revision", name="uq_agent_runtime_interaction_revision"
        ),
        {"schema": "core"},
    )

    run_id: Mapped[UUID] = mapped_column(ForeignKey("core.agent_runtime_runs.id"))
    revision: Mapped[int]
    kind: Mapped[str] = mapped_column(String(32))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    payload: Mapped[dict[str, JsonValue]] = mapped_column(JSONB, default=dict)
    decision: Mapped[str | None] = mapped_column(String(32))
    decision_key: Mapped[str | None] = mapped_column(String(120))


# Retain the original scope of pending confirmations issued before inbox retirement.
class AgentInboxItem(BaseModel):
    __tablename__ = "agent_inbox_items"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "user_id", "kind", "source_key", name="uq_agent_inbox_source"
        ),
        Index("ix_agent_inbox_recipient", "tenant_id", "user_id", "updated_at", "id"),
        {"schema": "core"},
    )

    tenant_id: Mapped[str] = mapped_column(String(128))
    user_id: Mapped[UUID]
    kind: Mapped[str] = mapped_column(String(32))
    source_key: Mapped[str] = mapped_column(String(200))
    state: Mapped[str] = mapped_column(String(32))
    source: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
