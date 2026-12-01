"""add_seed_schedule_quantity

Revision ID: f7a3b2c1d8e9
Revises: e6f2a9c4b7d1
Create Date: 2026-12-01 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f7a3b2c1d8e9"
down_revision: str | None = "e6f2a9c4b7d1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "seed_culture_schedule_tasks",
        sa.Column(
            "quantity",
            sa.Float(),
            nullable=True,
            comment="接种量（种子罐接种行）",
        ),
        schema="production",
    )


def downgrade() -> None:
    op.drop_column("seed_culture_schedule_tasks", "quantity", schema="production")
