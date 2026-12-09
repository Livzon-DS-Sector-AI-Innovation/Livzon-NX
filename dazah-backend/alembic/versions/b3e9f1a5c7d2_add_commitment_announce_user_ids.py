"""承诺公告生效推送接收人

``safety.feishu_app_settings`` 加列 ``commitment_announce_user_ids``
（JSON，open_id 列表）：当日全部签署人签完、承诺公告生效后，向这些
接收人（个人 DM）推送当日生效公告卡；空列表表示不推送。

Revision ID: b3e9f1a5c7d2
Revises: f2c7a9e4b1d8
Create Date: 2026-12-09 12:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "b3e9f1a5c7d2"
down_revision: str | None = "f2c7a9e4b1d8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "feishu_app_settings",
        sa.Column(
            "commitment_announce_user_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            server_default=sa.text("'[]'::jsonb"),
            comment="承诺公告生效后推送接收人 open_id 列表（个人 DM）",
        ),
        schema="safety",
    )


def downgrade() -> None:
    op.drop_column(
        "feishu_app_settings",
        "commitment_announce_user_ids",
        schema="safety",
    )
