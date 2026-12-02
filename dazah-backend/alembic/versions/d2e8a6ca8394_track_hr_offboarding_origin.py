"""Require trustworthy origin before automatically deleting an offboarding row."""

import sqlalchemy as sa

from alembic import op

revision = "d2e8a6ca8394"
down_revision = "c79e2ddfbdd5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "offboarding_records",
        sa.Column(
            "record_origin", sa.String(16), nullable=False, server_default="legacy"
        ),
        schema="hr",
    )
    op.add_column(
        "offboarding_records",
        sa.Column(
            "feishu_created_by_dazah",
            sa.Boolean(),
            nullable=False,
            server_default="false",
        ),
        schema="hr",
    )
    # Existing automatic intents were based on editable reasons. Retain the rows.
    op.execute(
        "UPDATE hr.offboarding_records "
        "SET feishu_delete_pending = false, feishu_delete_keeper_id = NULL "
        "WHERE feishu_delete_pending AND feishu_delete_keeper_id IS NOT NULL"
    )
    op.create_check_constraint(
        "ck_hr_offboarding_origin",
        "offboarding_records",
        "record_origin IN ('legacy', 'local', 'feishu', 'contact_event') "
        "AND (NOT feishu_created_by_dazah OR "
        "(feishu_record_id IS NOT NULL AND feishu_write_source_key IS NOT NULL)) "
        "AND (NOT feishu_delete_pending OR feishu_delete_keeper_id IS NULL OR "
        "(record_origin = 'contact_event' AND feishu_created_by_dazah))",
        schema="hr",
    )


def downgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM hr.offboarding_records
                WHERE feishu_delete_pending AND feishu_delete_keeper_id IS NOT NULL
            ) THEN
                RAISE EXCEPTION
                    'Cannot remove origin checks from a queued dedup delete';
            END IF;
        END;
        $$;
        """)
    op.drop_constraint(
        "ck_hr_offboarding_origin",
        "offboarding_records",
        type_="check",
        schema="hr",
    )
    op.drop_column("offboarding_records", "feishu_created_by_dazah", schema="hr")
    op.drop_column("offboarding_records", "record_origin", schema="hr")
