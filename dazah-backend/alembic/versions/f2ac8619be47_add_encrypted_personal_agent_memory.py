"""add encrypted personal agent memory

Revision ID: f2ac8619be47
Revises: b84c5e29a073
Create Date: 2026-12-17 10:13:35.353741
"""

import sqlalchemy as sa

from alembic import op

revision = "f2ac8619be47"
down_revision = "b84c5e29a073"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "agent_memory_user_preferences",
        sa.Column("memory_ciphertext", sa.Text(), nullable=True),
        schema="core",
    )


def downgrade() -> None:
    op.drop_column("agent_memory_user_preferences", "memory_ciphertext", schema="core")
