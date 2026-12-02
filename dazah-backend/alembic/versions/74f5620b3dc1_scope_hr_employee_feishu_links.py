"""Scope confirmed employee links to their Feishu roster."""

import sqlalchemy as sa

from alembic import op

revision = "74f5620b3dc1"
down_revision = "a9d147c2be63"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "employees",
        sa.Column(
            "feishu_source_key",
            sa.String(length=64),
            nullable=True,
            comment="已确认的员工名册来源摘要",
        ),
        schema="hr",
    )


def downgrade() -> None:
    op.drop_column("employees", "feishu_source_key", schema="hr")
