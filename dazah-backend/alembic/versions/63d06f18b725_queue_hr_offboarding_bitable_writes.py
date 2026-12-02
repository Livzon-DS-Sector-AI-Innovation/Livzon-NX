"""Keep unconfirmed offboarding Bitable writes with the local record."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "63d06f18b725"
down_revision = "9d17bc6fa842"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "offboarding_records",
        sa.Column(
            "feishu_write_pending", sa.Boolean(), server_default="false", nullable=False
        ),
        schema="hr",
    )
    op.add_column(
        "offboarding_records",
        sa.Column("feishu_write_source_key", sa.String(64)),
        schema="hr",
    )
    op.add_column(
        "offboarding_records",
        sa.Column("feishu_create_attempt", JSONB()),
        schema="hr",
    )
    op.create_index(
        "ix_hr_offboarding_pending_feishu",
        "offboarding_records",
        ["id"],
        schema="hr",
        postgresql_where=sa.text("feishu_write_pending AND NOT is_deleted"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_hr_offboarding_pending_feishu",
        table_name="offboarding_records",
        schema="hr",
    )
    for column in (
        "feishu_create_attempt",
        "feishu_write_source_key",
        "feishu_write_pending",
    ):
        op.drop_column("offboarding_records", column, schema="hr")
