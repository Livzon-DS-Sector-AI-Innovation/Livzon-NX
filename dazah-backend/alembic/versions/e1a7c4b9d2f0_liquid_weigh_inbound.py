"""Add warehouse liquid weigh inbound notification tables."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "e1a7c4b9d2f0"
down_revision: str | None = "d4a8c2b716ef"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA = "warehouse"


def _audit_columns() -> list[sa.Column]:
    return [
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
    ]


def upgrade() -> None:
    op.create_table(
        "liquid_weigh_notify_settings",
        *_audit_columns(),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("enabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "scale_base_url", sa.String(length=255), nullable=False, server_default=""
        ),
        sa.Column(
            "scale_username", sa.String(length=64), nullable=False, server_default=""
        ),
        sa.Column(
            "scale_organ_code", sa.String(length=32), nullable=False, server_default=""
        ),
        sa.Column("encrypted_scale_password", sa.String(length=1024), nullable=True),
        sa.Column(
            "recipient_open_ids",
            JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "recipient_chat_ids",
            JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        schema=_SCHEMA,
    )
    op.create_table(
        "liquid_weigh_tickets",
        *_audit_columns(),
        sa.Column("weight_code", sa.String(length=64), nullable=False),
        sa.Column("page_key", sa.String(length=64), nullable=False),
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
        sa.Column("feishu_record_id", sa.String(length=64), nullable=True),
        sa.Column("submitted_by_open_id", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        schema=_SCHEMA,
    )
    op.create_index(
        "uq_warehouse_liquid_weigh_tickets_weight_code",
        "liquid_weigh_tickets",
        ["weight_code"],
        unique=True,
        schema=_SCHEMA,
        postgresql_where=sa.text("is_deleted = false"),
    )
    op.create_index(
        "ix_warehouse_liquid_weigh_tickets_batch",
        "liquid_weigh_tickets",
        ["material_code", "year_month", "serial"],
        schema=_SCHEMA,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_warehouse_liquid_weigh_tickets_batch",
        table_name="liquid_weigh_tickets",
        schema=_SCHEMA,
    )
    op.drop_index(
        "uq_warehouse_liquid_weigh_tickets_weight_code",
        table_name="liquid_weigh_tickets",
        schema=_SCHEMA,
    )
    op.drop_table("liquid_weigh_tickets", schema=_SCHEMA)
    op.drop_table("liquid_weigh_notify_settings", schema=_SCHEMA)
