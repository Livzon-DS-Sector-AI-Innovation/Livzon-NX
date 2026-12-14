"""设施巡查通知的发送时间

Revision ID: c9d4e2a7b1f8
Revises: b8e4c1a7d2f6
Create Date: 2026-12-14 10:45:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c9d4e2a7b1f8"
down_revision: str | None = "b8e4c1a7d2f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "inspection_ledger_configs",
        sa.Column(
            "notify_time",
            sa.String(length=5),
            nullable=False,
            server_default="",
        ),
        schema="environment",
    )


def downgrade() -> None:
    op.drop_column("inspection_ledger_configs", "notify_time", schema="environment")
