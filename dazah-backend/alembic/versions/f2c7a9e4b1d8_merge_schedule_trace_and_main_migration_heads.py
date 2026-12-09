"""merge schedule trace and main migration heads

排产留痕（b7d4e9c2a1f5）与主线（4a78c37fb128）各自新增了迁移，这里合成一个 head。
不改任何结构；降级只撤掉这个合并点。

Revision ID: f2c7a9e4b1d8
Revises: b7d4e9c2a1f5, 4a78c37fb128
Create Date: 2026-12-09 08:45:00.000000
"""

# revision identifiers, used by Alembic.
revision: str = "f2c7a9e4b1d8"
down_revision: tuple[str, str] = ("b7d4e9c2a1f5", "4a78c37fb128")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
