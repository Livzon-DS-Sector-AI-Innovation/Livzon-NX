"""巡查通知记录已送达的接收人

Revision ID: e8a1c4d7b2f0
Revises: c3f8a1d6e2b4
Create Date: 2026-12-24 10:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "e8a1c4d7b2f0"
down_revision: str | None = "c3f8a1d6e2b4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "inspection_notifications",
        sa.Column(
            "delivered_open_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        schema="environment",
    )


def downgrade() -> None:
    op.drop_column(
        "inspection_notifications",
        "delivered_open_ids",
        schema="environment",
    )
