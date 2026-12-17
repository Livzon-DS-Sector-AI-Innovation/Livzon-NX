"""Add durable Agent inbox projections.

Revision ID: b84c5e29a073
Revises: 4a78c37fb128
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "b84c5e29a073"
down_revision = "4a78c37fb128"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "agent_inbox_items",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("identity.users.id")),
        sa.Column("updated_by", sa.Uuid(), sa.ForeignKey("identity.users.id")),
        sa.Column(
            "is_deleted", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column("tenant_id", sa.String(128), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("source_key", sa.String(200), nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("source", postgresql.JSONB(), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint(
            "tenant_id", "user_id", "kind", "source_key", name="uq_agent_inbox_source"
        ),
        schema="core",
    )
    op.create_index(
        "ix_agent_inbox_recipient",
        "agent_inbox_items",
        ["tenant_id", "user_id", "updated_at", "id"],
        schema="core",
    )


def downgrade() -> None:
    op.drop_table("agent_inbox_items", schema="core")
