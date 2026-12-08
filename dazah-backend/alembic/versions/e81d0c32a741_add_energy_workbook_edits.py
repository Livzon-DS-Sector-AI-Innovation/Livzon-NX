"""Store monthly energy workbook edits and custom worksheets."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "e81d0c32a741"
down_revision = "ad73c4f291b0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "workbook_edits",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("period", sa.Date(), nullable=False),
        sa.Column("dataset", sa.String(100), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("definition", postgresql.JSONB(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "is_deleted", sa.Boolean(), server_default=sa.false(), nullable=False
        ),
        schema="energy",
    )
    op.create_index(
        "uq_energy_workbook_edit",
        "workbook_edits",
        ["period", "dataset"],
        unique=True,
        schema="energy",
    )


def downgrade() -> None:
    op.drop_table("workbook_edits", schema="energy")
