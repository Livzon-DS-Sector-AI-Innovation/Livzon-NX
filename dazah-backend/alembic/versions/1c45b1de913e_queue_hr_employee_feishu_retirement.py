"""Persist pending directory cleanup for locally retired employees."""

import sqlalchemy as sa

from alembic import op

revision = "1c45b1de913e"
down_revision = "ce84857d04ab"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "employees",
        sa.Column(
            "feishu_retirement_pending",
            sa.Boolean(),
            server_default="false",
            nullable=False,
        ),
        schema="hr",
    )
    op.add_column(
        "employees",
        sa.Column("feishu_retirement_source_key", sa.String(64)),
        schema="hr",
    )
    op.create_index(
        "ix_hr_employee_pending_feishu_retirement",
        "employees",
        ["id"],
        schema="hr",
        postgresql_where=sa.text("is_deleted AND feishu_retirement_pending"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_hr_employee_pending_feishu_retirement", table_name="employees", schema="hr"
    )
    op.drop_column("employees", "feishu_retirement_source_key", schema="hr")
    op.drop_column("employees", "feishu_retirement_pending", schema="hr")
