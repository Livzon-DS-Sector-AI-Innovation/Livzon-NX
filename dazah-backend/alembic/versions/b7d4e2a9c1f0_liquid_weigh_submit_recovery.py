"""Track liquid weigh card delivery and patch recovery."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "b7d4e2a9c1f0"
down_revision: str | None = "f2c8a1d4e7b0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "liquid_weigh_tickets",
        sa.Column(
            "sent_targets",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        schema="warehouse",
    )
    op.add_column(
        "liquid_weigh_tickets",
        sa.Column(
            "cards_updated",
            sa.Boolean(),
            nullable=False,
            server_default="false",
        ),
        schema="warehouse",
    )


def downgrade() -> None:
    op.drop_column("liquid_weigh_tickets", "cards_updated", schema="warehouse")
    op.drop_column("liquid_weigh_tickets", "sent_targets", schema="warehouse")
