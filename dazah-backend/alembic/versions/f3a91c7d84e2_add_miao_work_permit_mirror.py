"""add miao work permit mirror and settings

妙搭作业票系统迁移：原作业票引擎下线，本平台改为只读台账。
- safety.feishu_app_settings 增加妙搭 API 地址/Key（加密）/同步开关/同步状态列
- 新建 safety.miao_work_permits 只读镜像表（id = 妙搭 permit UUID）
- 菜单「作业票审批」改名「作业票台账」

Revision ID: f3a91c7d84e2
Revises: b3d6f8a0c2e4
Create Date: 2026-12-03 10:00:00.000000
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f3a91c7d84e2"
down_revision: str = "b3d6f8a0c2e4"
branch_labels: None = None
depends_on: None = None


def upgrade() -> None:
    # ── 设置表：妙搭对接配置与同步状态 ──
    op.add_column(
        "feishu_app_settings",
        sa.Column(
            "miao_api_base_url",
            sa.String(length=200),
            nullable=False,
            server_default="",
            comment="妙搭作业票系统 OpenAPI 基址",
        ),
        schema="safety",
    )
    op.add_column(
        "feishu_app_settings",
        sa.Column(
            "miao_api_key",
            sa.Text(),
            nullable=True,
            comment="妙搭 OpenAPI Key（加密存储）",
        ),
        schema="safety",
    )
    op.add_column(
        "feishu_app_settings",
        sa.Column(
            "miao_sync_enabled",
            sa.Boolean(),
            nullable=False,
            server_default="false",
            comment="是否启用分钟级作业票镜像同步",
        ),
        schema="safety",
    )
    op.add_column(
        "feishu_app_settings",
        sa.Column(
            "miao_last_sync_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="上次作业票镜像同步时间",
        ),
        schema="safety",
    )
    op.add_column(
        "feishu_app_settings",
        sa.Column(
            "miao_last_sync_status",
            sa.String(length=16),
            nullable=True,
            comment="上次同步状态：ok / error / skipped",
        ),
        schema="safety",
    )
    op.add_column(
        "feishu_app_settings",
        sa.Column(
            "miao_last_sync_error",
            sa.Text(),
            nullable=True,
            comment="上次同步失败原因（脱敏）",
        ),
        schema="safety",
    )

    # ── 妙搭作业票只读镜像表 ──
    op.create_table(
        "miao_work_permits",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("permit_no", sa.String(length=64), nullable=False),
        sa.Column("permit_type", sa.String(length=8), nullable=False),
        sa.Column("permit_type_label", sa.String(length=32), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("status_label", sa.String(length=32), nullable=True),
        sa.Column("applicant_unit", sa.String(length=200), nullable=True),
        sa.Column("work_unit", sa.String(length=200), nullable=True),
        sa.Column("content", sa.Text(), nullable=True),
        sa.Column("location", sa.String(length=300), nullable=True),
        sa.Column("planned_start", sa.String(length=40), nullable=True),
        sa.Column("planned_end", sa.String(length=40), nullable=True),
        sa.Column("created_at_miao", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_miao", sa.String(length=64), nullable=True),
        sa.Column("applicant_name", sa.String(length=100), nullable=True),
        sa.Column("current_step", sa.Integer(), nullable=True),
        sa.Column("steps", JSONB(), nullable=True),
        sa.Column("detail", JSONB(), nullable=True),
        sa.Column("detail_fetched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        # BaseModel 公共列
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
        sa.Column("is_deleted", sa.Boolean(), server_default="false", nullable=False),
        sa.ForeignKeyConstraint(["created_by"], ["identity.users.id"]),
        sa.ForeignKeyConstraint(["updated_by"], ["identity.users.id"]),
        schema="safety",
    )
    op.create_index(
        "ix_miao_work_permits_no", "miao_work_permits", ["permit_no"], schema="safety"
    )
    op.create_index(
        "ix_miao_work_permits_type_status",
        "miao_work_permits",
        ["permit_type", "status"],
        schema="safety",
    )
    op.create_index(
        "ix_miao_work_permits_created",
        "miao_work_permits",
        ["created_at_miao"],
        schema="safety",
    )

    # ── 菜单改名：作业票审批 → 作业票台账 ──
    op.execute(
        "UPDATE identity.menus SET name = '作业票台账' "
        "WHERE key = 'work-permits' AND name = '作业票审批'"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE identity.menus SET name = '作业票审批' "
        "WHERE key = 'work-permits' AND name = '作业票台账'"
    )
    op.drop_table("miao_work_permits", schema="safety")
    for column in (
        "miao_last_sync_error",
        "miao_last_sync_status",
        "miao_last_sync_at",
        "miao_sync_enabled",
        "miao_api_key",
        "miao_api_base_url",
    ):
        op.drop_column("feishu_app_settings", column, schema="safety")
