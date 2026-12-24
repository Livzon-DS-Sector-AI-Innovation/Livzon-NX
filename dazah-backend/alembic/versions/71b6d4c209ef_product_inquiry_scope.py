"""Scope private conversations to their original product, workshop and stage."""

import sqlalchemy as sa

from alembic import op

revision = "71b6d4c209ef"
down_revision = "c3124b7e095f"
branch_labels = None
depends_on = None

TABLE = "fa_inquiry_threads"
SCOPE = (("workshop", 16, "103"), ("product", 16, "FA"), ("stage", 24, "fermentation"))


def upgrade() -> None:
    # All pre-existing conversations were restricted to FA fermentation at 103.
    for key, size, old in SCOPE:
        op.add_column(
            TABLE,
            sa.Column(key, sa.String(size), nullable=False, server_default=old),
            schema="production",
        )
        op.alter_column(TABLE, key, server_default=None, schema="production")
    op.create_index(
        "ix_inquiry_owner_scope",
        TABLE,
        ["owner_id", "workshop", "product", "stage", "updated_at"],
        schema="production",
        postgresql_where=sa.text("is_deleted = false"),
    )


def downgrade() -> None:
    # An older application would display other products' conversations under FA.
    op.execute("""
        DO $$ BEGIN
        LOCK TABLE production.fa_inquiry_threads IN ACCESS EXCLUSIVE MODE;
        IF EXISTS (SELECT 1 FROM production.fa_inquiry_threads
            WHERE (workshop, product, stage) <> ('103','FA','fermentation')) THEN
            RAISE EXCEPTION 'Cannot discard product scopes from private conversations';
        END IF;
        END $$;
    """)
    op.drop_index("ix_inquiry_owner_scope", table_name=TABLE, schema="production")
    for key, _, _ in reversed(SCOPE):
        op.drop_column(TABLE, key, schema="production")
