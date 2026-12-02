"""Keep regulatory notification review evidence and release unissued versions."""

import sqlalchemy as sa

from alembic import op

revision = "f2b4fc9c6a1a"
down_revision = "e353e6d6aee9"
branch_labels = None
depends_on = None

_SCHEMA = "regulatory_tracker"
_DISPATCH = "notification_dispatches"
_RECORD = "notification_records"
_OUTCOME = "ck_regulatory_notification_dispatch_outcome"
_REVIEW = "ck_regulatory_notification_dispatch_review"
_VERSION = "uq_regulatory_tracker_notification_record"
_RELEASE = "ck_regulatory_notification_record_notified_or_released"
_KEY = ["document_id", "recipient_open_id", "content_hash"]


def upgrade() -> None:
    op.add_column(
        _DISPATCH, sa.Column("reviewed_at", sa.DateTime(timezone=True)), schema=_SCHEMA,
    )
    op.add_column(_DISPATCH, sa.Column("reviewer_name", sa.String(100)), schema=_SCHEMA)
    op.add_column(_DISPATCH, sa.Column("review_note", sa.String(500)), schema=_SCHEMA)
    op.drop_constraint(_OUTCOME, _DISPATCH, type_="check", schema=_SCHEMA)
    op.create_check_constraint(
        _OUTCOME, _DISPATCH,
        "message_id IS NULL OR review_reason IS NULL OR reviewed_at IS NOT NULL",
        schema=_SCHEMA,
    )
    op.create_check_constraint(
        _REVIEW, _DISPATCH,
        "(reviewed_at IS NULL AND review_note IS NULL AND reviewer_name IS NULL) OR "
        "(reviewed_at IS NOT NULL AND review_note IS NOT NULL "
        "AND reviewer_name IS NOT NULL AND updated_by IS NOT NULL "
        "AND review_reason IS NOT NULL)",
        schema=_SCHEMA,
    )
    op.add_column(
        _RECORD, sa.Column("released_at", sa.DateTime(timezone=True)), schema=_SCHEMA,
    )
    op.create_check_constraint(
        _RELEASE, _RECORD, "released_at IS NULL OR notified_at IS NULL", schema=_SCHEMA,
    )
    op.drop_constraint(_VERSION, _RECORD, type_="unique", schema=_SCHEMA)
    op.create_index(
        _VERSION, _RECORD, _KEY, unique=True, schema=_SCHEMA,
        postgresql_where=sa.text("released_at IS NULL"),
    )


def downgrade() -> None:
    # Committed human judgments and released version history require preservation.
    op.execute(
        """
        DO $$ BEGIN
            IF EXISTS (
                SELECT 1 FROM regulatory_tracker.notification_dispatches
                WHERE reviewed_at IS NOT NULL
            ) OR EXISTS (
                SELECT 1 FROM regulatory_tracker.notification_records
                WHERE released_at IS NOT NULL
            ) THEN
                RAISE EXCEPTION 'Regulatory notification review history exists';
            END IF;
        END $$;
        """
    )
    op.drop_index(_VERSION, table_name=_RECORD, schema=_SCHEMA)
    op.create_unique_constraint(_VERSION, _RECORD, _KEY, schema=_SCHEMA)
    op.drop_constraint(_RELEASE, _RECORD, type_="check", schema=_SCHEMA)
    op.drop_column(_RECORD, "released_at", schema=_SCHEMA)
    op.drop_constraint(_REVIEW, _DISPATCH, type_="check", schema=_SCHEMA)
    op.drop_constraint(_OUTCOME, _DISPATCH, type_="check", schema=_SCHEMA)
    op.create_check_constraint(
        _OUTCOME, _DISPATCH, "message_id IS NULL OR review_reason IS NULL",
        schema=_SCHEMA,
    )
    for column in ("review_note", "reviewer_name", "reviewed_at"):
        op.drop_column(_DISPATCH, column, schema=_SCHEMA)
