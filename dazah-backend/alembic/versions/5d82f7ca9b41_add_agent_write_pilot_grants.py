"""Add independent, department-scoped Agent write grants.

Revision ID: 5d82f7ca9b41
Revises: 3b7f1a2c5e40
"""

import sqlalchemy as sa

from alembic import op

revision = "5d82f7ca9b41"
down_revision = "3b7f1a2c5e40"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "agent_write_pilot_grants",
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
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("identity.users.id"), nullable=False
        ),
        sa.Column("operation", sa.String(120), nullable=False),
        sa.Column(
            "department_id",
            sa.Uuid(),
            sa.ForeignKey("identity.departments.id"),
            nullable=False,
        ),
        schema="core",
    )
    op.create_index(
        "uq_agent_write_pilot_active",
        "agent_write_pilot_grants",
        ["tenant_id", "user_id", "operation", "department_id"],
        unique=True,
        postgresql_where=sa.text("NOT is_deleted"),
        schema="core",
    )


def downgrade() -> None:
    op.drop_table("agent_write_pilot_grants", schema="core")
