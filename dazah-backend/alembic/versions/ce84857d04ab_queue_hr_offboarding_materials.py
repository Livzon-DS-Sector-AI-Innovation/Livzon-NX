"""Keep committed offboarding material notifications eligible for delivery."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "ce84857d04ab"
down_revision = "63d06f18b725"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "offboarding_records",
        sa.Column(
            "materials_delivery_pending",
            sa.Boolean(),
            server_default="false",
            nullable=False,
        ),
        schema="hr",
    )
    op.add_column(
        "offboarding_records",
        sa.Column("materials_delivery_target", JSONB()),
        schema="hr",
    )
    op.add_column(
        "offboarding_records",
        sa.Column("materials_delivery_attempted_at", sa.DateTime(timezone=True)),
        schema="hr",
    )
    op.add_column(
        "offboarding_records",
        sa.Column("materials_message_id", sa.String(128)),
        schema="hr",
    )
    op.create_index(
        "ix_hr_offboarding_pending_materials",
        "offboarding_records",
        ["id"],
        schema="hr",
        postgresql_where=sa.text("materials_delivery_pending AND NOT is_deleted"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_hr_offboarding_pending_materials",
        table_name="offboarding_records",
        schema="hr",
    )
    for column in (
        "materials_message_id",
        "materials_delivery_attempted_at",
        "materials_delivery_target",
        "materials_delivery_pending",
    ):
        op.drop_column("offboarding_records", column, schema="hr")
