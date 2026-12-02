"""Keep the verified reason a pending offboarding update needs review."""

import sqlalchemy as sa

from alembic import op

revision = "f27ea5154321"
down_revision = "83fe36bb80aa"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "offboarding_records", sa.Column("feishu_write_issue", sa.String(24)),
        schema="hr",
    )
    op.create_check_constraint(
        "ck_hr_offboarding_write_issue",
        "offboarding_records",
        "feishu_write_issue IS NULL OR (feishu_update_fields IS NOT NULL "
        "AND feishu_write_issue IN "
        "('field_changed', 'missing_baseline', 'target_missing'))",
        schema="hr",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_hr_offboarding_write_issue", "offboarding_records",
        type_="check", schema="hr",
    )
    op.drop_column("offboarding_records", "feishu_write_issue", schema="hr")
