"""设施巡查通知接收人和当天发送记录

Revision ID: b8e4c1a7d2f6
Revises: a1b7e4c9d2f6
Create Date: 2026-12-14 10:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "b8e4c1a7d2f6"
down_revision: str | None = "a1b7e4c9d2f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "inspection_ledger_configs",
        sa.Column(
            "recipients",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        schema="environment",
    )
    op.add_column(
        "inspection_ledger_configs",
        sa.Column("last_notified_on", sa.Date(), nullable=True),
        schema="environment",
    )


def downgrade() -> None:
    op.drop_column(
        "inspection_ledger_configs", "last_notified_on", schema="environment"
    )
    op.drop_column("inspection_ledger_configs", "recipients", schema="environment")
