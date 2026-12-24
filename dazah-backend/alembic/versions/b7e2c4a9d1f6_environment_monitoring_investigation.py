"""监测异常通知保存调查说明

Revision ID: b7e2c4a9d1f6
Revises: 9c4e7a2d61bf
Create Date: 2026-12-23 16:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b7e2c4a9d1f6"
down_revision: str | None = "9c4e7a2d61bf"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "monitoring_notifications",
        "detail",
        existing_type=sa.String(500),
        type_=sa.String(2000),
        existing_nullable=False,
        schema="environment",
    )
    op.add_column(
        "monitoring_notifications",
        sa.Column(
            "investigation_text",
            sa.String(1000),
            nullable=False,
            server_default="",
        ),
        schema="environment",
    )
    op.add_column(
        "monitoring_notifications",
        sa.Column(
            "investigated_by",
            sa.String(128),
            nullable=False,
            server_default="",
        ),
        schema="environment",
    )
    op.add_column(
        "monitoring_notifications",
        sa.Column(
            "investigated_name",
            sa.String(100),
            nullable=False,
            server_default="",
        ),
        schema="environment",
    )
    op.add_column(
        "monitoring_notifications",
        sa.Column("investigated_at", sa.DateTime(timezone=True), nullable=True),
        schema="environment",
    )


def downgrade() -> None:
    op.drop_column(
        "monitoring_notifications", "investigated_at", schema="environment"
    )
    op.drop_column(
        "monitoring_notifications", "investigated_name", schema="environment"
    )
    op.drop_column(
        "monitoring_notifications", "investigated_by", schema="environment"
    )
    op.drop_column(
        "monitoring_notifications", "investigation_text", schema="environment"
    )
    op.alter_column(
        "monitoring_notifications",
        "detail",
        existing_type=sa.String(2000),
        type_=sa.String(500),
        existing_nullable=False,
        schema="environment",
    )
