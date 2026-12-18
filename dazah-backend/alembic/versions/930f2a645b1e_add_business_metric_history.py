"""Store on-demand observations in their respective business schemas."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "930f2a645b1e"
down_revision = "f2ac8619be47"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for schema in ("production", "energy"):
        op.create_table(
            "metric_history",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("tenant", sa.String(128), nullable=False),
            sa.Column("scope", sa.String(64), nullable=False),
            sa.Column("kind", sa.String(20), nullable=False),
            sa.Column("month", sa.Date(), nullable=False),
            sa.Column("digest", sa.String(64), nullable=False),
            sa.Column("payload", JSONB(), nullable=False),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.Column("created_by", sa.Uuid(), sa.ForeignKey("identity.users.id")),
            sa.Column("updated_by", sa.Uuid(), sa.ForeignKey("identity.users.id")),
            sa.Column(
                "is_deleted", sa.Boolean(), server_default=sa.false(), nullable=False
            ),
            sa.UniqueConstraint(
                "tenant", "scope", "digest", name="uq_metric_observation"
            ),
            schema=schema,
        )
        op.create_index(
            "ix_metric_period",
            "metric_history",
            ["tenant", "scope", "kind", "month", "created_at"],
            schema=schema,
        )


def downgrade() -> None:
    for schema in ("energy", "production"):
        op.drop_table("metric_history", schema=schema)
