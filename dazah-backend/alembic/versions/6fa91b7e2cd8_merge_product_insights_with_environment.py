"""Join product-scoped conversations and environmental notifications."""

revision = "6fa91b7e2cd8"
down_revision = ("71b6d4c209ef", "f2b8d4a1c6e9")
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Both parents already contain all required schema changes."""


def downgrade() -> None:
    """Return to the parent revisions without altering either schema."""
