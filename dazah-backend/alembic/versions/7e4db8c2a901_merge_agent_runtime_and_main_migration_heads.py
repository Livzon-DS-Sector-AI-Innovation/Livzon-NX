"""Merge the Agent Runtime and main migration histories.

Revision ID: 7e4db8c2a901
Revises: 4c8e2b9d6a51, c9d4e7f2a8b1
Create Date: 2026-11-30
"""

from collections.abc import Sequence

revision: str = "7e4db8c2a901"
down_revision: tuple[str, str] = ("4c8e2b9d6a51", "c9d4e7f2a8b1")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Join the histories without changing the schema."""


def downgrade() -> None:
    """Restore both parent heads without changing the schema."""
