"""环保设置记录监测历史拉取进度

Revision ID: e4c8a2f6b1d0
Revises: d2a8c4e6b917
Create Date: 2026-12-11 17:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e4c8a2f6b1d0"
down_revision: str | None = "d2a8c4e6b917"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "feishu_app_settings",
        sa.Column("pull_status", sa.String(16), nullable=False, server_default=""),
        schema="environment",
    )
    op.add_column(
        "feishu_app_settings",
        sa.Column("pull_done", sa.Integer(), nullable=False, server_default="0"),
        schema="environment",
    )
    op.add_column(
        "feishu_app_settings",
        sa.Column("pull_total", sa.Integer(), nullable=False, server_default="0"),
        schema="environment",
    )
    op.add_column(
        "feishu_app_settings",
        sa.Column("pull_message", sa.String(200), nullable=False, server_default=""),
        schema="environment",
    )
    op.add_column(
        "feishu_app_settings",
        sa.Column("pull_error", sa.String(200), nullable=False, server_default=""),
        schema="environment",
    )
    op.add_column(
        "feishu_app_settings",
        sa.Column("pull_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        schema="environment",
    )


def downgrade() -> None:
    op.drop_column("feishu_app_settings", "pull_heartbeat_at", schema="environment")
    op.drop_column("feishu_app_settings", "pull_error", schema="environment")
    op.drop_column("feishu_app_settings", "pull_message", schema="environment")
    op.drop_column("feishu_app_settings", "pull_done", schema="environment")
    op.drop_column("feishu_app_settings", "pull_total", schema="environment")
    op.drop_column("feishu_app_settings", "pull_status", schema="environment")
