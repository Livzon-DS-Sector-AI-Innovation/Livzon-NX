"""安全承诺安全部确认与汇总推送设置

- ``safety.safety_commitment_reports`` 加安全部确认三列（确认时间/确认人/
  来源 feishu|web），飞书卡片与平台确认二者互斥，任一确认另一失效。
- ``safety.feishu_app_settings`` 加 commitment_safety_user_ids（安全部人员，
  汇总推送与确认对象）与 commitment_summary_push_time（汇总推送时间）。

Revision ID: b3d6f8a0c2e4
Revises: c8e1f3a7d9b4
Create Date: 2026-12-03 18:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "b3d6f8a0c2e4"
down_revision: str | None = "c8e1f3a7d9b4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

jsonb = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.add_column(
        "safety_commitment_reports",
        sa.Column(
            "safety_confirmed_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="安全部确认时间",
        ),
        schema="safety",
    )
    op.add_column(
        "safety_commitment_reports",
        sa.Column(
            "safety_confirmed_by",
            sa.String(100),
            nullable=True,
            comment="安全部确认人 open_id",
        ),
        schema="safety",
    )
    op.add_column(
        "safety_commitment_reports",
        sa.Column(
            "safety_confirm_source",
            sa.String(20),
            nullable=True,
            comment="安全部确认来源: feishu/web",
        ),
        schema="safety",
    )
    op.add_column(
        "feishu_app_settings",
        sa.Column(
            "commitment_safety_user_ids",
            jsonb,
            nullable=True,
            comment="安全部人员 open_id 列表（汇总推送/确认）",
        ),
        schema="safety",
    )
    op.add_column(
        "feishu_app_settings",
        sa.Column(
            "commitment_summary_push_time",
            sa.String(5),
            nullable=True,
            server_default="14:00",
            comment="汇总内容推送安全部的时间（HH:mm，上海时区）",
        ),
        schema="safety",
    )


def downgrade() -> None:
    op.drop_column(
        "feishu_app_settings", "commitment_summary_push_time", schema="safety"
    )
    op.drop_column(
        "feishu_app_settings", "commitment_safety_user_ids", schema="safety"
    )
    op.drop_column(
        "safety_commitment_reports", "safety_confirm_source", schema="safety"
    )
    op.drop_column("safety_commitment_reports", "safety_confirmed_by", schema="safety")
    op.drop_column("safety_commitment_reports", "safety_confirmed_at", schema="safety")
