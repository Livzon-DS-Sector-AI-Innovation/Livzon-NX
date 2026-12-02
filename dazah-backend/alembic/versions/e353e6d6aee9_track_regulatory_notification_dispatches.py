"""Persist regulatory notification dispatches before sending to Feishu."""

import sqlalchemy as sa

from alembic import op

revision = "e353e6d6aee9"
down_revision = "b5f7042b96fa"
branch_labels = None
depends_on = None

_SCHEMA = "regulatory_tracker"
_DISPATCHES = "notification_dispatches"
_RECORDS = "notification_records"
_DISPATCH_LINK = "fk_regulatory_notification_records_dispatch"
_DISPATCH_RECORDS = "ix_regulatory_notification_records_dispatch_id"


def upgrade() -> None:
    op.create_table(
        _DISPATCHES,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("identity.users.id")),
        sa.Column("updated_by", sa.Uuid(), sa.ForeignKey("identity.users.id")),
        sa.Column("is_deleted", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("recipient_open_id", sa.String(255), nullable=False),
        sa.Column("destination_key", sa.String(64), nullable=False),
        sa.Column("card_title", sa.String(255), nullable=False),
        sa.Column("card_content", sa.Text(), nullable=False),
        sa.Column("message_id", sa.String(128)),
        sa.Column("review_reason", sa.String(48)),
        sa.CheckConstraint(
            "message_id IS NULL OR review_reason IS NULL",
            name="ck_regulatory_notification_dispatch_outcome",
        ),
        schema=_SCHEMA,
    )
    op.create_index(
        "ix_regulatory_notification_dispatch_pending", _DISPATCHES, ["created_at"],
        schema=_SCHEMA,
        postgresql_where=sa.text(
            "message_id IS NULL AND review_reason IS NULL AND NOT is_deleted"
        ),
    )
    op.add_column(_RECORDS, sa.Column("dispatch_id", sa.Uuid()), schema=_SCHEMA)
    op.create_foreign_key(
        _DISPATCH_LINK, _RECORDS, _DISPATCHES, ["dispatch_id"], ["id"],
        source_schema=_SCHEMA, referent_schema=_SCHEMA,
    )
    op.create_index(_DISPATCH_RECORDS, _RECORDS, ["dispatch_id"], schema=_SCHEMA)
    op.alter_column(_RECORDS, "notified_at", nullable=True, schema=_SCHEMA)


def downgrade() -> None:
    # Pending or review deliveries must be resolved before removing dispatch state.
    op.alter_column(_RECORDS, "notified_at", nullable=False, schema=_SCHEMA)
    op.drop_index(_DISPATCH_RECORDS, table_name=_RECORDS, schema=_SCHEMA)
    op.drop_constraint(_DISPATCH_LINK, _RECORDS, type_="foreignkey", schema=_SCHEMA)
    op.drop_column(_RECORDS, "dispatch_id", schema=_SCHEMA)
    op.drop_table(_DISPATCHES, schema=_SCHEMA)
