"""环保设置保存污染源平台连接，生产环境不再依赖写死的环境变量

Revision ID: c8b3f7c1e420
Revises: c7a2e6b9d318
Create Date: 2026-12-11 16:10:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c8b3f7c1e420"
down_revision: str | None = "c7a2e6b9d318"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "feishu_app_settings",
        sa.Column(
            "monitoring_base_url", sa.String(200), nullable=False, server_default=""
        ),
        schema="environment",
    )
    op.add_column(
        "feishu_app_settings",
        sa.Column(
            "monitoring_login", sa.String(100), nullable=False, server_default=""
        ),
        schema="environment",
    )
    op.add_column(
        "feishu_app_settings",
        sa.Column(
            "monitoring_password_md5",
            sa.String(500),
            nullable=False,
            server_default="",
        ),
        schema="environment",
    )


def downgrade() -> None:
    op.drop_column(
        "feishu_app_settings", "monitoring_password_md5", schema="environment"
    )
    op.drop_column("feishu_app_settings", "monitoring_login", schema="environment")
    op.drop_column("feishu_app_settings", "monitoring_base_url", schema="environment")
