"""Persist workshop-scoped analysis, review and verified cases."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "eb571c604af3"
down_revision = "d9ce37b640a1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "production_insights",
        sa.Column("id", sa.Uuid(), primary_key=True),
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
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("identity.users.id")),
        sa.Column("updated_by", sa.Uuid(), sa.ForeignKey("identity.users.id")),
        sa.Column("is_deleted", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("workshop", sa.String(16), nullable=False),
        sa.Column("product", sa.String(16), nullable=False),
        sa.Column("stage", sa.String(24), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("snapshot", JSONB(), nullable=False),
        sa.CheckConstraint("revision > 0", name="ck_insight_revision"),
        sa.CheckConstraint(
            "state in ('open','pending','review','closed','accepted')",
            name="ck_insight_state",
        ),
        sa.CheckConstraint(
            "source in ('production','equipment','anomaly')", name="ck_insight_source"
        ),
        schema="production",
    )
    op.create_index(
        "ux_insight_scope_digest",
        "production_insights",
        ["workshop", "product", "stage", "digest"],
        schema="production",
        unique=True,
        postgresql_where=sa.text("is_deleted = false"),
    )
    op.create_index(
        "ix_insight_scope_state",
        "production_insights",
        ["workshop", "product", "stage", "state", "updated_at"],
        schema="production",
    )


def downgrade() -> None:
    op.drop_table("production_insights", schema="production")
