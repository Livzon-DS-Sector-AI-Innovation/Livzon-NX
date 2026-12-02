"""Track the applied Feishu source and version for change action plans."""

import sqlalchemy as sa

from alembic import op

revision = "6a90dc43f791"
down_revision = "8dd19ac3bf42"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "quality_change_action_plans",
        sa.Column("feishu_source_key", sa.String(64), nullable=True),
        schema="quality",
    )
    op.add_column(
        "quality_change_action_plans",
        sa.Column(
            "feishu_source_updated_at", sa.DateTime(timezone=True), nullable=True
        ),
        schema="quality",
    )


def downgrade() -> None:
    op.drop_column(
        "quality_change_action_plans", "feishu_source_updated_at", schema="quality"
    )
    op.drop_column("quality_change_action_plans", "feishu_source_key", schema="quality")
