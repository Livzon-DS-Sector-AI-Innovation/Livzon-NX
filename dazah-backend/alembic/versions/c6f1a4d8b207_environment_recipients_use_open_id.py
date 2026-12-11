"""站点责任人改为按飞书 open_id 唯一，本地用户可空

Revision ID: c6f1a4d8b207
Revises: c5d9b2e8a104
Create Date: 2026-12-11 14:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c6f1a4d8b207"
down_revision: str | None = "c5d9b2e8a104"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "monitoring_recipients",
        "user_id",
        existing_type=sa.Uuid(),
        nullable=True,
        schema="environment",
    )
    op.execute(
        "DROP INDEX IF EXISTS environment.uq_environment_monitoring_recipients_active"
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_environment_monitoring_recipients_active
            ON environment.monitoring_recipients (station_mn, feishu_open_id)
            WHERE is_deleted = false
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP INDEX IF EXISTS environment.uq_environment_monitoring_recipients_active"
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_environment_monitoring_recipients_active
            ON environment.monitoring_recipients (station_mn, user_id)
            WHERE is_deleted = false
        """
    )
    op.alter_column(
        "monitoring_recipients",
        "user_id",
        existing_type=sa.Uuid(),
        nullable=False,
        schema="environment",
    )
