"""Record operators' evidence when reconciling certificate reminders."""

import sqlalchemy as sa

from alembic import op

revision = "e2b93865fdca"
down_revision = "a65d810e32bf"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "certificate_reminder_notifications",
        sa.Column("review_note", sa.String(500)),
        schema="registration",
    )


def downgrade() -> None:
    op.drop_column(
        "certificate_reminder_notifications", "review_note", schema="registration"
    )
