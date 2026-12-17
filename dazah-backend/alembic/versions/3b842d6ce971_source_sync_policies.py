"""Keep scheduling overrides and execution history separate from credentials."""

import sqlalchemy as sa

from alembic import op

revision = "3b842d6ce971"
down_revision = "f8d29a71bc04"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "source_sync_policies",
        sa.Column("source", sa.String(160), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("minutes", sa.Integer()),
        sa.Column("daily_at", sa.String(5)),
        sa.Column("next_due", sa.DateTime(timezone=True)),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        schema="core",
    )
    op.create_index(
        "ix_sync_due", "source_sync_policies", ["enabled", "next_due"], schema="core"
    )
    op.create_table(
        "source_sync_logs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("source", sa.String(160), nullable=False),
        sa.Column("trigger", sa.String(32), nullable=False),
        sa.Column("actor", sa.String(128), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("success", sa.Boolean(), nullable=False),
        sa.Column("rows", sa.Integer()),
        sa.Column("detail", sa.String(256)),
        schema="core",
    )
    op.create_index(
        "ix_sync_source_time",
        "source_sync_logs",
        ["source", "started_at"],
        schema="core",
    )


def downgrade() -> None:
    op.drop_table("source_sync_logs", schema="core")
    op.drop_table("source_sync_policies", schema="core")
