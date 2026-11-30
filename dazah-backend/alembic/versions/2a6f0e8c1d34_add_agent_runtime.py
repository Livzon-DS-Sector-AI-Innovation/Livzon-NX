"""Add durable Agent runs, events and interactions.

Revision ID: 2a6f0e8c1d34
Revises: c7e3a1b9d5f2
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "2a6f0e8c1d34"
down_revision = "c7e3a1b9d5f2"
branch_labels = None
depends_on = None


def audit_columns() -> list[sa.Column]:
    return [
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("identity.users.id")),
        sa.Column("updated_by", sa.Uuid(), sa.ForeignKey("identity.users.id")),
        sa.Column(
            "is_deleted", sa.Boolean(), server_default=sa.false(), nullable=False
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "agent_runtime_runs",
        *audit_columns(),
        sa.Column("tenant_id", sa.String(128), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "session_id",
            sa.Uuid(),
            sa.ForeignKey("core.agent_sessions.id"),
            nullable=False,
        ),
        sa.Column("message_id", sa.Uuid(), nullable=False),
        sa.Column("session_version", sa.Integer(), nullable=False),
        sa.Column("impersonated", sa.Boolean(), nullable=False),
        sa.Column("request_key", sa.String(120), nullable=False),
        sa.Column("replenishment", JSONB()),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("fence", sa.Integer(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("claims", sa.Integer(), nullable=False),
        sa.Column("tool_calls", sa.Integer(), nullable=False),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("result", JSONB()),
        sa.Column("fault_code", sa.String(80)),
        sa.Column("checkpoint", JSONB(), nullable=False),
        sa.UniqueConstraint(
            "tenant_id", "user_id", "request_key", name="uq_agent_runtime_request"
        ),
        schema="core",
    )
    op.create_index(
        "ix_agent_runtime_claim",
        "agent_runtime_runs",
        ["status", "lease_until", "created_at"],
        schema="core",
    )
    op.create_index(
        "ix_agent_runtime_session",
        "agent_runtime_runs",
        ["session_id", "status"],
        schema="core",
    )
    op.create_index(
        "ix_core_agent_runtime_runs_user_id",
        "agent_runtime_runs",
        ["user_id"],
        schema="core",
    )
    op.create_table(
        "agent_runtime_events",
        *audit_columns(),
        sa.Column(
            "run_id",
            sa.Uuid(),
            sa.ForeignKey("core.agent_runtime_runs.id"),
            nullable=False,
        ),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("data", JSONB(), nullable=False),
        sa.UniqueConstraint(
            "run_id", "sequence", name="uq_agent_runtime_event_sequence"
        ),
        schema="core",
    )
    op.create_table(
        "agent_runtime_interactions",
        *audit_columns(),
        sa.Column(
            "run_id",
            sa.Uuid(),
            sa.ForeignKey("core.agent_runtime_runs.id"),
            nullable=False,
        ),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column("decision", sa.String(32)),
        sa.Column("decision_key", sa.String(120)),
        sa.UniqueConstraint(
            "run_id", "revision", name="uq_agent_runtime_interaction_revision"
        ),
        schema="core",
    )


def downgrade() -> None:
    op.drop_table("agent_runtime_interactions", schema="core")
    op.drop_table("agent_runtime_events", schema="core")
    op.drop_table("agent_runtime_runs", schema="core")
