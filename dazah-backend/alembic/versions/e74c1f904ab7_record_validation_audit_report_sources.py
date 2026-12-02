"""Record the exact input files of each newly generated audit report."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "e74c1f904ab7"
down_revision = "f27ea5154321"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "validation_audit_reports",
        sa.Column(
            "source_files",
            postgresql.JSONB(none_as_null=True),
            nullable=True,
            comment="报告生成时实际审核的文件与解析正文校验值",
        ),
        schema="registration",
    )


def downgrade() -> None:
    op.drop_column("validation_audit_reports", "source_files", schema="registration")
