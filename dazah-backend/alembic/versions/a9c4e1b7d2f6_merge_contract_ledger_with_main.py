"""Merge the procurement contract ledger with the current main head.

Revision ID: a9c4e1b7d2f6
Revises: 6dc2a743b815, e7b3c9a1d4f2
"""

from collections.abc import Sequence

revision: str = "a9c4e1b7d2f6"
down_revision: tuple[str, str] = ("6dc2a743b815", "e7b3c9a1d4f2")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Record that both migration paths have been applied."""


def downgrade() -> None:
    """Restore the two parent version markers without changing their schemas."""
