"""Persist original Feishu create fields for safe replay."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "47cb8826d053"
down_revision = "6a90dc43f791"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "quality_change_action_plans",
        sa.Column("feishu_create_fields", JSONB(none_as_null=True), nullable=True),
        schema="quality",
    )


def downgrade() -> None:
    op.drop_column(
        "quality_change_action_plans", "feishu_create_fields", schema="quality"
    )
