"""设施巡查异常通知保存调查说明

Revision ID: c3f8a1d6e2b4
Revises: b7e2c4a9d1f6
Create Date: 2026-12-23 16:50:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "c3f8a1d6e2b4"
down_revision: str | None = "b7e2c4a9d1f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _base_columns() -> list[sa.Column]:
    return [
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default="false"),
    ]


def _base_constraints() -> tuple[sa.Constraint, ...]:
    return (
        sa.ForeignKeyConstraint(["created_by"], ["identity.users.id"]),
        sa.ForeignKeyConstraint(["updated_by"], ["identity.users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )


def upgrade() -> None:
    op.create_table(
        "inspection_notifications",
        *_base_columns(),
        *_base_constraints(),
        sa.Column("table_id", sa.String(64), nullable=False),
        sa.Column("workshop", sa.String(100), nullable=False, server_default=""),
        sa.Column("notify_day", sa.Date(), nullable=False),
        sa.Column("success", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("detail", sa.String(4000), nullable=False, server_default=""),
        sa.Column(
            "investigation_text",
            sa.String(1000),
            nullable=False,
            server_default="",
        ),
        sa.Column("investigated_by", sa.String(128), nullable=False, server_default=""),
        sa.Column(
            "investigated_name", sa.String(100), nullable=False, server_default=""
        ),
        sa.Column("investigated_at", sa.DateTime(timezone=True), nullable=True),
        schema="environment",
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_environment_inspection_notifications_active
            ON environment.inspection_notifications (table_id, notify_day)
            WHERE is_deleted = false
        """
    )


def downgrade() -> None:
    op.drop_table("inspection_notifications", schema="environment")
