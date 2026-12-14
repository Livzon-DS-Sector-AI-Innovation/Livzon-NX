"""环保隐患台账的飞书多维表格绑定

Revision ID: d2a8c4e6b917
Revises: c8b3f7c1e420
Create Date: 2026-12-11 16:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "d2a8c4e6b917"
down_revision: str | None = "c8b3f7c1e420"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "hazard_ledger_configs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("app_token", sa.String(100), nullable=False, server_default=""),
        sa.Column(
            "tables",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("last_tested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_test_status", sa.String(16), nullable=False, server_default=""),
        sa.Column("last_test_error", sa.String(200), nullable=False, server_default=""),
        sa.ForeignKeyConstraint(["created_by"], ["identity.users.id"]),
        sa.ForeignKeyConstraint(["updated_by"], ["identity.users.id"]),
        sa.PrimaryKeyConstraint("id"),
        schema="environment",
    )
    op.create_index(
        "uq_environment_hazard_ledger_configs_active",
        "hazard_ledger_configs",
        ["is_deleted"],
        unique=True,
        schema="environment",
        postgresql_where=sa.text("is_deleted = false"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_environment_hazard_ledger_configs_active",
        table_name="hazard_ledger_configs",
        schema="environment",
    )
    op.drop_table("hazard_ledger_configs", schema="environment")
