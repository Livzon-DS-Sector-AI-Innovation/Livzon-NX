"""Keep explicit Feishu offboarding delete requests across transaction failures."""

import sqlalchemy as sa

from alembic import op

revision = "da7b63f42c11"
down_revision = "a49d20c7e31f"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "offboarding_records",
        sa.Column(
            "feishu_delete_pending",
            sa.Boolean(),
            nullable=False,
            server_default="false",
        ),
        schema="hr",
    )
    op.create_check_constraint(
        "ck_hr_offboarding_pending_delete_target",
        "offboarding_records",
        "NOT feishu_delete_pending OR "
        "(NOT is_deleted AND NOT feishu_delete_confirmed "
        "AND feishu_record_id IS NOT NULL AND feishu_write_source_key IS NOT NULL "
        "AND COALESCE(feishu_create_attempt, 'null'::jsonb) = 'null'::jsonb)",
        schema="hr",
    )
    op.create_index(
        "ix_hr_offboarding_pending_delete",
        "offboarding_records",
        ["id"],
        schema="hr",
        postgresql_where=sa.text("feishu_delete_pending"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_hr_offboarding_pending_delete",
        table_name="offboarding_records",
        schema="hr",
    )
    op.drop_constraint(
        "ck_hr_offboarding_pending_delete_target",
        "offboarding_records",
        type_="check",
        schema="hr",
    )
    op.drop_column("offboarding_records", "feishu_delete_pending", schema="hr")
