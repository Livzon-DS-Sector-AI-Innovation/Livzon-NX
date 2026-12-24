"""Merge monitoring investigation migrations with the current main head.

Revision ID: f2b8d4a1c6e9
Revises: c3124b7e095f, e8a1c4d7b2f0
"""

from collections.abc import Sequence

revision: str = "f2b8d4a1c6e9"
down_revision: tuple[str, str] = ("c3124b7e095f", "e8a1c4d7b2f0")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Record that both migration paths have been applied."""


def downgrade() -> None:
    """Restore the two parent version markers without changing their schemas."""
