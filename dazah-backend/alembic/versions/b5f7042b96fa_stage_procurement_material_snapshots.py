"""Stage procurement material catalogs before publishing a complete snapshot."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "b5f7042b96fa"
down_revision = "d6a538279c40"
branch_labels = None
depends_on = None

_SCHEMA = "procurement"
_STAGE = "material_catalog_snapshot_stage"
_TIMESTAMP_COLUMNS = (
    ("material_catalog_records", "feishu_created_time"),
    ("material_catalog_records", "feishu_last_modified_time"),
    ("material_source_configs", "last_successful_modified_time"),
)


def upgrade() -> None:
    op.create_table(
        _STAGE,
        sa.Column("run_id", sa.Uuid(), primary_key=True),
        sa.Column("feishu_record_id", sa.String(128), primary_key=True),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        schema=_SCHEMA,
    )
    for table, column in _TIMESTAMP_COLUMNS:
        op.alter_column(
            table, column, existing_type=sa.Integer(), type_=sa.BigInteger(),
            schema=_SCHEMA,
        )


def downgrade() -> None:
    # Existing millisecond values may exceed integer range and block downgrade.
    for table, column in reversed(_TIMESTAMP_COLUMNS):
        op.alter_column(
            table, column, existing_type=sa.BigInteger(), type_=sa.Integer(),
            schema=_SCHEMA,
        )
    op.drop_table(_STAGE, schema=_SCHEMA)
