"""drop_seed_schedule_done

Revision ID: c4d8e2f6a9b3
Revises: f7a3b2c1d8e9
Create Date: 2026-12-01 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c4d8e2f6a9b3"
down_revision: str | None = "f7a3b2c1d8e9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_column("seed_culture_schedule_tasks", "done", schema="production")


def downgrade() -> None:
    op.add_column(
        "seed_culture_schedule_tasks",
        sa.Column(
            "done",
            sa.Boolean(),
            nullable=False,
            server_default="false",
            comment="完成勾选",
        ),
        schema="production",
    )
