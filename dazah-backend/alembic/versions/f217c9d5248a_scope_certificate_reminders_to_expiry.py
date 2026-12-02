"""Scope certificate reminder uniqueness to the recorded expiry date."""

import sqlalchemy as sa

from alembic import op

revision = "f217c9d5248a"
down_revision = "e2b93865fdca"
branch_labels = None
depends_on = None

_SCHEMA = "registration"
_TABLE = "certificate_reminder_notifications"
_INDEX = "uq_registration_certificate_reminder_notification"
_LEGACY_KEY = ["entry_id", "recipient_open_id", "reminder_days"]


def upgrade() -> None:
    op.drop_index(_INDEX, table_name=_TABLE, schema=_SCHEMA)
    op.create_index(
        _INDEX,
        _TABLE,
        [*_LEGACY_KEY, "expiry_date"],
        unique=True,
        schema=_SCHEMA,
        postgresql_nulls_not_distinct=True,
        postgresql_where=sa.text("cancelled_at IS NULL"),
    )


def downgrade() -> None:
    # PostgreSQL rejects the old key if active receipts span multiple dates.
    op.drop_index(_INDEX, table_name=_TABLE, schema=_SCHEMA)
    op.create_index(
        _INDEX,
        _TABLE,
        _LEGACY_KEY,
        unique=True,
        schema=_SCHEMA,
        postgresql_where=sa.text("cancelled_at IS NULL"),
    )
