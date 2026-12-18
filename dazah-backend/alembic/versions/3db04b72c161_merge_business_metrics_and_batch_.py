"""merge business metrics and batch archives

Revision ID: 3db04b72c161
Revises: 824c3fe5d961, 930f2a645b1e
Create Date: 2026-12-17 14:22:58.720271
"""

from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "3db04b72c161"
down_revision: tuple[str, str] = ("824c3fe5d961", "930f2a645b1e")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
