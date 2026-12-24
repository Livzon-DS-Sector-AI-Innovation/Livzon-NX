"""Merge inspection ledger snapshots with the current main head.

Revision ID: c9e4a7b2d1f0
Revises: 6fa91b7e2cd8, a8c3e1f6b2d4
"""

from collections.abc import Sequence

revision: str = "c9e4a7b2d1f0"
down_revision: tuple[str, str] = ("6fa91b7e2cd8", "a8c3e1f6b2d4")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Record that both migration paths have been applied."""


def downgrade() -> None:
    """Restore the two parent version markers without changing their schemas."""
