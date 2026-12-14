"""采购合同台账：飞书电子表格配置和同步行。

Revision ID: e7b3c9a1d4f2
Revises: d4a8c2e6b1f0
Create Date: 2026-12-14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "e7b3c9a1d4f2"
down_revision: str | None = "d4a8c2e6b1f0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "contract_ledger_configs",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("updated_by", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column(
            "is_deleted",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
        sa.Column(
            "config_key",
            sa.String(length=64),
            server_default="contract-ledger",
            nullable=False,
            comment="配置业务键",
        ),
        sa.Column(
            "source_url",
            sa.String(length=1024),
            nullable=False,
            comment="飞书电子表格原始链接",
        ),
        sa.Column(
            "spreadsheet_token",
            sa.String(length=128),
            nullable=False,
            comment="解析后的电子表格 token",
        ),
        sa.Column(
            "spreadsheet_title",
            sa.String(length=255),
            server_default="",
            nullable=False,
            comment="电子表格标题",
        ),
        sa.Column(
            "sheets",
            postgresql.JSONB(),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
            comment="可见子表及是否识别为合同台账",
        ),
        sa.Column(
            "last_test_status",
            sa.String(length=32),
            server_default="not_tested",
            nullable=False,
            comment="最近测试状态",
        ),
        sa.Column(
            "last_test_error",
            sa.Text(),
            server_default="",
            nullable=False,
            comment="最近测试错误",
        ),
        sa.Column(
            "last_tested_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="最近测试时间",
        ),
        sa.Column(
            "sync_status",
            sa.String(length=32),
            server_default="not_synced",
            nullable=False,
            comment="同步状态",
        ),
        sa.Column(
            "sync_error",
            sa.Text(),
            server_default="",
            nullable=False,
            comment="最近同步错误",
        ),
        sa.Column(
            "sync_started_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="本次同步开始时间",
        ),
        sa.Column(
            "last_synced_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="最近成功同步时间",
        ),
        sa.Column(
            "synced_row_count",
            sa.Integer(),
            server_default="0",
            nullable=False,
            comment="最近成功同步的合同行数",
        ),
        sa.ForeignKeyConstraint(["created_by"], ["identity.users.id"]),
        sa.ForeignKeyConstraint(["updated_by"], ["identity.users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "config_key",
            name="uq_procurement_contract_ledger_config_key",
        ),
        schema="procurement",
    )
    op.create_table(
        "contract_ledger_rows",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("updated_by", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column(
            "is_deleted",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
        sa.Column("config_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("sheet_id", sa.String(length=64), nullable=False),
        sa.Column(
            "sheet_name",
            sa.String(length=128),
            server_default="",
            nullable=False,
        ),
        sa.Column("source_row", sa.Integer(), nullable=False),
        sa.Column(
            "serial_no",
            sa.String(length=32),
            server_default="",
            nullable=False,
        ),
        sa.Column("signed_on", sa.Date(), nullable=True),
        sa.Column(
            "signed_on_text",
            sa.String(length=32),
            server_default="",
            nullable=False,
        ),
        sa.Column("year", sa.Integer(), nullable=True),
        sa.Column("month", sa.Integer(), nullable=True),
        sa.Column(
            "contract_name",
            sa.String(length=255),
            server_default="",
            nullable=False,
        ),
        sa.Column(
            "counterparty",
            sa.String(length=255),
            server_default="",
            nullable=False,
        ),
        sa.Column(
            "contract_number",
            sa.String(length=128),
            server_default="",
            nullable=False,
        ),
        sa.Column(
            "total_amount",
            sa.String(length=64),
            server_default="",
            nullable=False,
        ),
        sa.Column(
            "amount_excluding_tax",
            sa.String(length=64),
            server_default="",
            nullable=False,
        ),
        sa.Column(
            "taxpayer_id",
            sa.String(length=64),
            server_default="",
            nullable=False,
        ),
        sa.Column(
            "signer",
            sa.String(length=64),
            server_default="",
            nullable=False,
        ),
        sa.Column("remark", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "tax_rate",
            sa.String(length=32),
            server_default="",
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["created_by"], ["identity.users.id"]),
        sa.ForeignKeyConstraint(["updated_by"], ["identity.users.id"]),
        sa.ForeignKeyConstraint(
            ["config_id"],
            ["procurement.contract_ledger_configs.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        schema="procurement",
    )
    op.create_index(
        "ix_procurement_contract_ledger_rows_year_month",
        "contract_ledger_rows",
        ["year", "month"],
        schema="procurement",
    )
    op.create_index(
        "ix_procurement_contract_ledger_rows_signer",
        "contract_ledger_rows",
        ["signer"],
        schema="procurement",
    )
    op.create_index(
        "ix_procurement_contract_ledger_rows_contract_name",
        "contract_ledger_rows",
        ["contract_name"],
        schema="procurement",
    )
    op.create_index(
        "ix_procurement_contract_ledger_rows_sheet_row",
        "contract_ledger_rows",
        ["config_id", "sheet_id", "source_row"],
        schema="procurement",
    )


def downgrade() -> None:
    op.drop_index(
        "ix_procurement_contract_ledger_rows_sheet_row",
        table_name="contract_ledger_rows",
        schema="procurement",
    )
    op.drop_index(
        "ix_procurement_contract_ledger_rows_contract_name",
        table_name="contract_ledger_rows",
        schema="procurement",
    )
    op.drop_index(
        "ix_procurement_contract_ledger_rows_signer",
        table_name="contract_ledger_rows",
        schema="procurement",
    )
    op.drop_index(
        "ix_procurement_contract_ledger_rows_year_month",
        table_name="contract_ledger_rows",
        schema="procurement",
    )
    op.drop_table("contract_ledger_rows", schema="procurement")
    op.drop_table("contract_ledger_configs", schema="procurement")
