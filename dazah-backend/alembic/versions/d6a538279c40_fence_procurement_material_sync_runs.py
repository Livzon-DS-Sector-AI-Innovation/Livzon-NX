"""Fence procurement material sync writes to the current run."""

import sqlalchemy as sa

from alembic import op

revision = "d6a538279c40"
down_revision = "f217c9d5248a"
branch_labels = None
depends_on = None

_TABLE = "material_source_configs"
_SCHEMA = "procurement"
_CHECK = "ck_material_source_active_sync_run"


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column("sync_run_id", sa.Uuid()), schema=_SCHEMA)
    op.create_check_constraint(
        _CHECK,
        _TABLE,
        "sync_run_id IS NULL OR "
        "(sync_status = 'syncing' AND sync_heartbeat_at IS NOT NULL)",
        schema=_SCHEMA,
    )


def downgrade() -> None:
    op.drop_constraint(_CHECK, _TABLE, type_="check", schema=_SCHEMA)
    op.drop_column(_TABLE, "sync_run_id", schema=_SCHEMA)
