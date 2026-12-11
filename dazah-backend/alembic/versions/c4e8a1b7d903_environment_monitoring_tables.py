"""污染源监测站点、因子和读数

Revision ID: c4e8a1b7d903
Revises: b3e9f1a5c7d2
Create Date: 2026-12-11 14:10:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "c4e8a1b7d903"
down_revision: str | None = "b3e9f1a5c7d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _base_columns() -> list[sa.Column]:
    return [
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
    ]


def _base_constraints() -> tuple[sa.Constraint, ...]:
    return (
        sa.ForeignKeyConstraint(["created_by"], ["identity.users.id"]),
        sa.ForeignKeyConstraint(["updated_by"], ["identity.users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS environment")
    op.create_table(
        "monitoring_stations",
        *_base_columns(),
        *_base_constraints(),
        sa.Column("mn", sa.String(32), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("pollute_type", sa.String(16), nullable=False, server_default=""),
        sa.Column(
            "pollute_type_name", sa.String(16), nullable=False, server_default=""
        ),
        sa.Column("oper_state", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("oper_state_name", sa.String(16), nullable=False, server_default=""),
        sa.Column("is_online", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("latest_data_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_sync_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_failure_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "last_failure_reason", sa.String(200), nullable=False, server_default=""
        ),
        schema="environment",
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_environment_monitoring_stations_mn_active
            ON environment.monitoring_stations (mn) WHERE is_deleted = false
        """
    )
    op.create_table(
        "monitoring_factor_defs",
        *_base_columns(),
        *_base_constraints(),
        sa.Column("code", sa.String(32), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("unit", sa.String(32), nullable=False, server_default=""),
        schema="environment",
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_environment_monitoring_factor_defs_code_active
            ON environment.monitoring_factor_defs (code) WHERE is_deleted = false
        """
    )
    op.create_table(
        "monitoring_readings",
        *_base_columns(),
        *_base_constraints(),
        sa.Column("station_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("granularity", sa.String(16), nullable=False),
        sa.Column("data_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("factor_code", sa.String(32), nullable=False),
        sa.Column("value", sa.Numeric(18, 6), nullable=True),
        sa.Column("flag", sa.String(8), nullable=False, server_default=""),
        sa.ForeignKeyConstraint(["station_id"], ["environment.monitoring_stations.id"]),
        schema="environment",
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_environment_monitoring_readings_active
            ON environment.monitoring_readings
            (station_id, granularity, data_time, factor_code)
            WHERE is_deleted = false
        """
    )


def downgrade() -> None:
    op.drop_table("monitoring_readings", schema="environment")
    op.drop_table("monitoring_factor_defs", schema="environment")
    op.drop_table("monitoring_stations", schema="environment")
