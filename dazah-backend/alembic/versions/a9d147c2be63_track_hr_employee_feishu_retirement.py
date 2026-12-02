"""Remember the exact source of intentionally removed employee records."""

import sqlalchemy as sa

from alembic import op

revision = "a9d147c2be63"
down_revision = "c4b2d89201fe"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "employees",
        sa.Column(
            "feishu_retired_record_key",
            sa.String(length=64),
            nullable=True,
            comment="已移除员工档案所属飞书表与记录标识摘要",
        ),
        schema="hr",
    )
    op.create_index(
        "ix_employees_feishu_retired_record_key",
        "employees",
        ["feishu_retired_record_key"],
        schema="hr",
        postgresql_where=sa.text(
            "is_deleted AND feishu_retired_record_key IS NOT NULL"
        ),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_employees_feishu_retired_record_key", table_name="employees", schema="hr"
    )
    op.drop_column("employees", "feishu_retired_record_key", schema="hr")
