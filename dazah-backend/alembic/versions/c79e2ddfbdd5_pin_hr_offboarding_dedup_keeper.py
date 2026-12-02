"""Retain the keeper for each queued or confirmed automatic offboarding delete."""

import sqlalchemy as sa

from alembic import op

revision = "c79e2ddfbdd5"
down_revision = "da7b63f42c11"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "offboarding_records",
        sa.Column("feishu_delete_keeper_id", sa.Uuid(), nullable=True),
        schema="hr",
    )
    op.create_foreign_key(
        "fk_hr_offboarding_delete_keeper",
        "offboarding_records",
        "offboarding_records",
        ["feishu_delete_keeper_id"],
        ["id"],
        source_schema="hr",
        referent_schema="hr",
    )
    op.create_check_constraint(
        "ck_hr_offboarding_delete_keeper",
        "offboarding_records",
        "feishu_delete_keeper_id IS NULL OR "
        "((feishu_delete_pending OR feishu_delete_confirmed) "
        "AND feishu_delete_keeper_id <> id)",
        schema="hr",
    )


def downgrade() -> None:
    # The previous worker treats keeperless pending deletes as explicit requests.
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM hr.offboarding_records
                WHERE feishu_delete_pending AND feishu_delete_keeper_id IS NOT NULL
            ) THEN
                RAISE EXCEPTION 'Cannot remove the keeper from a queued dedup delete';
            END IF;
        END;
        $$;
        """)
    op.drop_constraint(
        "ck_hr_offboarding_delete_keeper",
        "offboarding_records",
        type_="check",
        schema="hr",
    )
    op.drop_constraint(
        "fk_hr_offboarding_delete_keeper",
        "offboarding_records",
        type_="foreignkey",
        schema="hr",
    )
    op.drop_column("offboarding_records", "feishu_delete_keeper_id", schema="hr")
