"""Persist only the approved fields of a pending offboarding update."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "88b0f94657c1"
down_revision = "d2e8a6ca8394"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "offboarding_records",
        sa.Column("feishu_update_fields", postgresql.JSONB(none_as_null=True)),
        schema="hr",
    )
    op.create_check_constraint(
        "ck_hr_offboarding_pending_update_fields",
        "offboarding_records",
        "feishu_update_fields IS NULL OR (feishu_write_pending "
        "AND feishu_record_id IS NOT NULL "
        "AND jsonb_typeof(feishu_update_fields) = 'object' "
        "AND feishu_update_fields <> '{}'::jsonb)",
        schema="hr",
    )


def downgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM hr.offboarding_records
                WHERE feishu_write_pending AND NOT is_deleted
                  AND feishu_record_id IS NOT NULL
            ) THEN
                RAISE EXCEPTION
                    'Cannot downgrade pending offboarding updates to full-row writes';
            END IF;
        END;
        $$;
        """)
    op.drop_constraint(
        "ck_hr_offboarding_pending_update_fields",
        "offboarding_records",
        type_="check",
        schema="hr",
    )
    op.drop_column("offboarding_records", "feishu_update_fields", schema="hr")
