"""Persist HR Feishu departure events with the contact snapshot."""

import sqlalchemy as sa

from alembic import op

revision = "9d17bc6fa842"
down_revision = "74f5620b3dc1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "feishu_offboarding_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("contact_open_id", sa.String(64), nullable=False),
        sa.Column(
            "employee_id", sa.Uuid(), sa.ForeignKey("hr.employees.id"), nullable=False
        ),
        sa.Column("employee_number", sa.String(64), nullable=False),
        sa.Column("account_status", sa.String(1), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("state", sa.String(12), nullable=False, server_default="pending"),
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
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default="false"),
        sa.UniqueConstraint(
            "contact_open_id", "occurred_at", name="uq_hr_feishu_offboard_transition"
        ),
        sa.CheckConstraint(
            "account_status IN ('2', '4')", name="ck_hr_feishu_offboard_status"
        ),
        sa.CheckConstraint(
            "state IN ('pending', 'completed', 'cancelled')",
            name="ck_hr_feishu_offboard_state",
        ),
        schema="hr",
    )
    op.create_index(
        "ix_hr_feishu_offboard_pending",
        "feishu_offboarding_events",
        ["occurred_at", "id"],
        schema="hr",
        postgresql_where=sa.text("state = 'pending'"),
    )


def downgrade() -> None:
    op.drop_table("feishu_offboarding_events", schema="hr")
