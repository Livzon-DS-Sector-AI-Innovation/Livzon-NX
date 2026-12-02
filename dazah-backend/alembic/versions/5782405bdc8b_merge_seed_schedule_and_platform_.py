"""merge seed schedule and platform revisions

Revision ID: 5782405bdc8b
Revises: c4d8e2f6a9b3, f2b4fc9c6a1a
Create Date: 2026-12-02 13:24:01.019371
"""
from collections.abc import Sequence

revision: str = "5782405bdc8b"
down_revision: tuple[str, str] = ("c4d8e2f6a9b3", "f2b4fc9c6a1a")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
