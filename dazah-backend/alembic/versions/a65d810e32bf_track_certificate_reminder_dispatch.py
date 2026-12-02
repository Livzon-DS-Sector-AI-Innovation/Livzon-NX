"""Track certificate reminder attempts before calling the message provider."""

import sqlalchemy as sa

from alembic import op

revision = "a65d810e32bf"
down_revision = "d46ea2319bf0"
branch_labels = None
depends_on = None

_SCHEMA = "registration"
_TABLE = "certificate_reminder_notifications"
_UNIQUE = "uq_registration_certificate_reminder_notification"
_KEY = ["entry_id", "recipient_open_id", "reminder_days"]
_DISPATCH_INDEX = "ix_registration_certificate_reminder_dispatch_id"


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column("dispatch_id", sa.Uuid()), schema=_SCHEMA)
    op.add_column(_TABLE, sa.Column("message_id", sa.String(128)), schema=_SCHEMA)
    op.add_column(
        _TABLE, sa.Column("cancelled_at", sa.DateTime(timezone=True)), schema=_SCHEMA
    )
    op.alter_column(_TABLE, "notified_at", nullable=True, schema=_SCHEMA)
    op.drop_constraint(_UNIQUE, _TABLE, type_="unique", schema=_SCHEMA)
    op.create_index(
        _UNIQUE, _TABLE, _KEY, unique=True, schema=_SCHEMA,
        postgresql_where=sa.text("cancelled_at IS NULL"),
    )
    op.create_index(_DISPATCH_INDEX, _TABLE, ["dispatch_id"], schema=_SCHEMA)


def downgrade() -> None:
    # Restoring NOT NULL stops downgrade if unconfirmed attempts still exist.
    op.alter_column(_TABLE, "notified_at", nullable=False, schema=_SCHEMA)
    op.drop_index(_UNIQUE, table_name=_TABLE, schema=_SCHEMA)
    op.create_unique_constraint(_UNIQUE, _TABLE, _KEY, schema=_SCHEMA)
    op.drop_index(_DISPATCH_INDEX, table_name=_TABLE, schema=_SCHEMA)
    for column in ("cancelled_at", "message_id", "dispatch_id"):
        op.drop_column(_TABLE, column, schema=_SCHEMA)
