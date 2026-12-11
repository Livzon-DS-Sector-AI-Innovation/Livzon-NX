"""环保飞书凭证、站点责任人和监测通知记录

Revision ID: c5d9b2e8a104
Revises: c4e8a1b7d903
Create Date: 2026-12-11 14:20:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "c5d9b2e8a104"
down_revision: str | None = "c4e8a1b7d903"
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
        "feishu_app_settings",
        *_base_columns(),
        *_base_constraints(),
        sa.Column("app_id", sa.String(64), nullable=False, server_default=""),
        sa.Column("app_secret", sa.String(500), nullable=False, server_default=""),
        sa.Column("last_tested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_test_status", sa.String(16), nullable=False, server_default=""),
        sa.Column("last_test_error", sa.String(200), nullable=False, server_default=""),
        sa.Column(
            "anomaly_ratio", sa.Numeric(6, 2), nullable=False, server_default="1.5"
        ),
        sa.Column("trend_points", sa.Integer(), nullable=False, server_default="3"),
        schema="environment",
    )
    op.create_table(
        "monitoring_recipients",
        *_base_columns(),
        *_base_constraints(),
        sa.Column("station_mn", sa.String(32), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("feishu_open_id", sa.String(128), nullable=False),
        sa.Column("display_name", sa.String(100), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["identity.users.id"]),
        schema="environment",
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_environment_monitoring_recipients_active
            ON environment.monitoring_recipients (station_mn, user_id)
            WHERE is_deleted = false
        """
    )
    op.create_table(
        "monitoring_notifications",
        *_base_columns(),
        *_base_constraints(),
        sa.Column("station_mn", sa.String(32), nullable=False),
        sa.Column("factor_code", sa.String(32), nullable=False),
        sa.Column("condition", sa.String(16), nullable=False),
        sa.Column("notify_day", sa.Date(), nullable=False),
        sa.Column("success", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("detail", sa.String(500), nullable=False, server_default=""),
        sa.Column("data_time", sa.DateTime(timezone=True), nullable=True),
        schema="environment",
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_environment_monitoring_notifications_active
            ON environment.monitoring_notifications
            (station_mn, factor_code, condition, notify_day)
            WHERE is_deleted = false
        """
    )


def downgrade() -> None:
    op.drop_table("monitoring_notifications", schema="environment")
    op.drop_table("monitoring_recipients", schema="environment")
    op.drop_table("feishu_app_settings", schema="environment")
