"""设施巡查通知按车间记下当天已发出的表

Revision ID: d4a8c2e6b1f0
Revises: c9d4e2a7b1f8
Create Date: 2026-12-14 12:20:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "d4a8c2e6b1f0"
down_revision: str | None = "c9d4e2a7b1f8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "inspection_ledger_configs",
        sa.Column(
            "notify_sent",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        schema="environment",
    )


def downgrade() -> None:
    op.drop_column("inspection_ledger_configs", "notify_sent", schema="environment")
