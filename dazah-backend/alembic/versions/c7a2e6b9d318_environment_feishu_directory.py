"""缓存飞书通讯录，供环保设置多选责任人

Revision ID: c7a2e6b9d318
Revises: c6f1a4d8b207
Create Date: 2026-12-11 14:40:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c7a2e6b9d318"
down_revision: str | None = "c6f1a4d8b207"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "feishu_directory",
        sa.Column("feishu_open_id", sa.String(128), nullable=False),
        sa.Column("display_name", sa.String(100), nullable=False),
        sa.PrimaryKeyConstraint("feishu_open_id"),
        schema="environment",
    )


def downgrade() -> None:
    op.drop_table("feishu_directory", schema="environment")
