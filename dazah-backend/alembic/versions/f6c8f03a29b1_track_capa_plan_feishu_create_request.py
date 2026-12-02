"""Persist original CAPA plan create requests to resume them safely."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "f6c8f03a29b1"
down_revision = "47cb8826d053"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "capa_plan_tracks",
        sa.Column("feishu_create_request", JSONB(none_as_null=True), nullable=True),
        schema="quality",
    )


def downgrade() -> None:
    op.drop_column("capa_plan_tracks", "feishu_create_request", schema="quality")
