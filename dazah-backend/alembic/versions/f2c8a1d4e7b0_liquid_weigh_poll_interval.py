"""Add liquid weigh poll interval in minutes."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f2c8a1d4e7b0"
down_revision: str | None = "e1a7c4b9d2f0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "liquid_weigh_notify_settings",
        sa.Column(
            "poll_interval_minutes",
            sa.Integer(),
            nullable=False,
            server_default="5",
        ),
        schema="warehouse",
    )
    op.add_column(
        "liquid_weigh_notify_settings",
        sa.Column("last_polled_at", sa.DateTime(timezone=True), nullable=True),
        schema="warehouse",
    )


def downgrade() -> None:
    op.drop_column(
        "liquid_weigh_notify_settings", "last_polled_at", schema="warehouse"
    )
    op.drop_column(
        "liquid_weigh_notify_settings",
        "poll_interval_minutes",
        schema="warehouse",
    )
