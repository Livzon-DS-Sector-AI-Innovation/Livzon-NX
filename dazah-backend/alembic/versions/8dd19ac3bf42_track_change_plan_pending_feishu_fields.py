"""Track pending Feishu fields for change action plans."""

import sqlalchemy as sa

from alembic import op

revision = "8dd19ac3bf42"
down_revision = "411016814cdf"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "quality_change_action_plans",
        sa.Column("pending_feishu_fields", sa.ARRAY(sa.String(64)), nullable=True),
        schema="quality",
    )


def downgrade() -> None:
    op.drop_column(
        "quality_change_action_plans", "pending_feishu_fields", schema="quality"
    )
