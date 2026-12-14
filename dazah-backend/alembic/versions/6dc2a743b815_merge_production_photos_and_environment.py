"""Merge production photo archives and the environment inspection migrations.

Revision ID: 6dc2a743b815
Revises: 4c81d6f209e7, d4a8c2e6b1f0
"""

from collections.abc import Sequence

revision: str = "6dc2a743b815"
down_revision: tuple[str, str] = ("4c81d6f209e7", "d4a8c2e6b1f0")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Record that both independent migration paths have been applied."""


def downgrade() -> None:
    """Restore the two parent version markers without changing their schemas."""
