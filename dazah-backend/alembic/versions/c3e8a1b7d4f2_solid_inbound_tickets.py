"""Add solid inbound tickets for non-tank weigh cards."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "c3e8a1b7d4f2"
down_revision: str | None = "b7d4e2a9c1f0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA = "warehouse"


def upgrade() -> None:
    op.create_table(
        "solid_inbound_tickets",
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
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column(
            "is_deleted",
            sa.Boolean(),
            server_default="false",
            nullable=False,
        ),
        sa.Column("weight_code", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column(
            "material_name", sa.String(length=128), nullable=False, server_default=""
        ),
        sa.Column(
            "material_code", sa.String(length=64), nullable=False, server_default=""
        ),
        sa.Column("batch_no", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("year_month", sa.String(length=4), nullable=False, server_default=""),
        sa.Column("serial", sa.Integer(), nullable=True),
        sa.Column(
            "draft_fields",
            JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "scale_snapshot",
            JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "message_ids",
            JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "sent_targets",
            JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "cards_updated",
            sa.Boolean(),
            nullable=False,
            server_default="false",
        ),
        sa.Column("feishu_record_id", sa.String(length=64), nullable=True),
        sa.Column("submitted_by_open_id", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        schema=_SCHEMA,
    )
    op.create_index(
        "uq_warehouse_solid_inbound_tickets_weight_code",
        "solid_inbound_tickets",
        ["weight_code"],
        unique=True,
        schema=_SCHEMA,
        postgresql_where=sa.text("is_deleted = false"),
    )
    op.create_index(
        "ix_warehouse_solid_inbound_tickets_batch",
        "solid_inbound_tickets",
        ["material_code", "year_month", "serial"],
        schema=_SCHEMA,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_warehouse_solid_inbound_tickets_batch",
        table_name="solid_inbound_tickets",
        schema=_SCHEMA,
    )
    op.drop_index(
        "uq_warehouse_solid_inbound_tickets_weight_code",
        table_name="solid_inbound_tickets",
        schema=_SCHEMA,
    )
    op.drop_table("solid_inbound_tickets", schema=_SCHEMA)
