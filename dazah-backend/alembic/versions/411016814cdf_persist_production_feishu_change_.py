"""Persist production Feishu change notifications.

Revision ID: 411016814cdf
Revises: 056856e47708
"""

import sqlalchemy as sa

from alembic import op

revision = "411016814cdf"
down_revision = "056856e47708"
branch_labels = None
depends_on = None

_SCHEMA = "production"
_TABLE = "feishu_sync_events"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("config_id", sa.Uuid, nullable=False),
        sa.Column("event_key", sa.String(64), nullable=False),
        sa.Column("source_key", sa.String(64), nullable=False),
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("attempts", sa.Integer, server_default=sa.text("0"), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.String(64)),
        sa.PrimaryKeyConstraint("config_id", "event_key"),
        sa.ForeignKeyConstraint(
            ["config_id"],
            [f"{_SCHEMA}.production_feishu_configs.id"],
            ondelete="CASCADE",
        ),
        schema=_SCHEMA,
    )
    op.create_index(
        "ix_production_feishu_events_due",
        _TABLE,
        ["next_attempt_at", "config_id"],
        postgresql_where=sa.text("completed_at IS NULL"),
        schema=_SCHEMA,
    )
    op.create_index(
        "ix_production_feishu_events_completed",
        _TABLE,
        ["completed_at"],
        postgresql_where=sa.text("completed_at IS NOT NULL"),
        schema=_SCHEMA,
    )


def downgrade() -> None:
    op.execute(f"""
        DO $$ BEGIN
            LOCK TABLE {_SCHEMA}.{_TABLE} IN ACCESS EXCLUSIVE MODE;
            IF EXISTS (SELECT 1 FROM {_SCHEMA}.{_TABLE} WHERE completed_at IS NULL) THEN
                RAISE EXCEPTION 'Pending production Feishu events prevent downgrade';
            END IF;
        END $$;
    """)
    op.drop_table(_TABLE, schema=_SCHEMA)
