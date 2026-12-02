"""Retain source-scoped confirmations of explicit Feishu contract deletions."""

import sqlalchemy as sa

from alembic import op

revision = "d3fe739c8a20"
down_revision = "f6c8f03a29b1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "contract_management",
        sa.Column(
            "feishu_deleted_record_key",
            sa.String(length=64),
            nullable=True,
            comment="显式删除已确认的飞书表与记录标识摘要",
        ),
        schema="hr",
    )
    op.create_index(
        "ix_contract_management_feishu_deleted_record_key",
        "contract_management",
        ["feishu_deleted_record_key"],
        schema="hr",
        postgresql_where=sa.text(
            "is_deleted AND feishu_deleted_record_key IS NOT NULL"
        ),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_contract_management_feishu_deleted_record_key",
        table_name="contract_management",
        schema="hr",
    )
    op.drop_column("contract_management", "feishu_deleted_record_key", schema="hr")
