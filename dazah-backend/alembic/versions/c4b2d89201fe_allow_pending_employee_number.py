"""Align the employee table with onboarding before a number is assigned."""

import sqlalchemy as sa

from alembic import op

revision = "c4b2d89201fe"
down_revision = "d3fe739c8a20"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "employees",
        "employee_number",
        existing_type=sa.String(length=32),
        nullable=True,
        schema="hr",
    )


def downgrade() -> None:
    # PostgreSQL rejects this if any employee still lacks an assigned number.
    op.alter_column(
        "employees",
        "employee_number",
        existing_type=sa.String(length=32),
        nullable=False,
        schema="hr",
    )
