"""Distinguish confirmed Feishu deletions from snapshot absences."""

import sqlalchemy as sa

from alembic import op

revision = "a49d20c7e31f"
down_revision = "1c45b1de913e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "offboarding_records",
        sa.Column(
            "feishu_delete_confirmed",
            sa.Boolean(),
            nullable=False,
            server_default="false",
        ),
        schema="hr",
    )


def downgrade() -> None:
    op.drop_column("offboarding_records", "feishu_delete_confirmed", schema="hr")
