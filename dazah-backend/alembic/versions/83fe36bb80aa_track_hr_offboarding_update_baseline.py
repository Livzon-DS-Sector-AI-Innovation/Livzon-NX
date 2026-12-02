"""Retain the first local field baseline for pending offboarding updates."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "83fe36bb80aa"
down_revision = "88b0f94657c1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "offboarding_records",
        sa.Column("feishu_update_baseline", postgresql.JSONB(none_as_null=True)),
        schema="hr",
    )
    op.create_check_constraint(
        "ck_hr_offboarding_update_baseline",
        "offboarding_records",
        "feishu_update_baseline IS NULL OR (feishu_update_fields IS NOT NULL "
        "AND jsonb_typeof(feishu_update_baseline) = 'object' "
        "AND feishu_update_baseline <> '{}'::jsonb "
        "AND NOT jsonb_path_exists(feishu_update_baseline, "
        "'$.* ? (@.type() != \"string\")'))",
        schema="hr",
    )


def downgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM hr.offboarding_records
                WHERE feishu_update_fields IS NOT NULL AND NOT is_deleted
            ) THEN
                RAISE EXCEPTION 'Cannot downgrade pending offboarding updates'
                    ' without conflict checks';
            END IF;
        END;
        $$;
        """)
    op.drop_constraint(
        "ck_hr_offboarding_update_baseline",
        "offboarding_records",
        type_="check",
        schema="hr",
    )
    op.drop_column("offboarding_records", "feishu_update_baseline", schema="hr")
