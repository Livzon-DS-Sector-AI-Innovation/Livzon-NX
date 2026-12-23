"""记录排产原表在历史冻结前的内容摘要，不重写旧存档。"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d9ce37b640a1"
down_revision: str = "9c4e7a2d61bf"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "schedule_excel_archives",
        sa.Column(
            "feishu_fingerprint",
            sa.String(64),
            nullable=True,
            comment="飞书工作表来源及冻结前排产内容摘要",
        ),
        schema="production",
    )


def downgrade() -> None:
    op.drop_column("schedule_excel_archives", "feishu_fingerprint", schema="production")
