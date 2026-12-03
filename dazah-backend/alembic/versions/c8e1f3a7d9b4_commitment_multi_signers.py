"""安全承诺多签署人（包保三责任人都要手写签名）

- ``safety.safety_commitment_signatures`` 唯一约束从「每日一条」改为
  「每日 × 每位签署人一条」（report_date, signer_open_id 软删内唯一），
  signer_open_id 收紧为非空。
- ``safety.feishu_app_settings`` 加列 commitment_signers（签署人列表
  [{role,name,open_id}]，替代弃用的 commitment_signer_open_id 单值列）。

Revision ID: c8e1f3a7d9b4
Revises: 5782405bdc8b
Create Date: 2026-12-03 10:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "c8e1f3a7d9b4"
down_revision: str | None = "5782405bdc8b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_index(
        "uq_safety_commitment_signatures_date",
        table_name="safety_commitment_signatures",
        schema="safety",
    )
    op.alter_column(
        "safety_commitment_signatures",
        "signer_open_id",
        existing_type=sa.String(100),
        nullable=False,
        schema="safety",
    )
    op.create_index(
        "uq_safety_commitment_signatures_date_signer",
        "safety_commitment_signatures",
        ["report_date", "signer_open_id"],
        unique=True,
        postgresql_where=sa.text("is_deleted = false"),
        schema="safety",
    )
    op.add_column(
        "feishu_app_settings",
        sa.Column(
            "commitment_signers",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            comment=(
            "承诺签署人列表（包保三责任人 [{role,name,open_id}]，"
            "3 人都要手写签）"
        ),
        ),
        schema="safety",
    )


def downgrade() -> None:
    op.drop_column(
        "feishu_app_settings", "commitment_signers", schema="safety"
    )
    op.drop_index(
        "uq_safety_commitment_signatures_date_signer",
        table_name="safety_commitment_signatures",
        schema="safety",
    )
    # 回退前需人工清理同日多签署人的重复行（本功能上线前不存在该数据）
    op.alter_column(
        "safety_commitment_signatures",
        "signer_open_id",
        existing_type=sa.String(100),
        nullable=True,
        schema="safety",
    )
    op.create_index(
        "uq_safety_commitment_signatures_date",
        "safety_commitment_signatures",
        ["report_date"],
        unique=True,
        postgresql_where=sa.text("is_deleted = false"),
        schema="safety",
    )
