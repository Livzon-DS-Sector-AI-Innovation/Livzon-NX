"""Personal FA inquiry threads and ordered, permission-scoped answers."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "c3124b7e095f"
down_revision = "eb571c604af3"
branch_labels = None
depends_on = None


def _base() -> list[sa.Column]:
    return [
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("identity.users.id")),
        sa.Column("updated_by", sa.Uuid(), sa.ForeignKey("identity.users.id")),
        sa.Column("is_deleted", sa.Boolean(), server_default="false", nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        "fa_inquiry_threads",
        *_base(),
        sa.Column(
            "owner_id", sa.Uuid(), sa.ForeignKey("identity.users.id"), nullable=False
        ),
        sa.Column("title", sa.String(80), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("sources", JSONB(), nullable=False),
        sa.CheckConstraint("revision > 0", name="ck_fa_inquiry_revision"),
        schema="production",
    )
    op.create_index(
        "ix_fa_inquiry_owner",
        "fa_inquiry_threads",
        ["owner_id", "updated_at"],
        schema="production",
        postgresql_where=sa.text("is_deleted = false"),
    )
    op.create_table(
        "fa_inquiry_turns",
        *_base(),
        sa.Column(
            "thread_id",
            sa.Uuid(),
            sa.ForeignKey("production.fa_inquiry_threads.id"),
            nullable=False,
        ),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("question", sa.String(2000), nullable=False),
        sa.Column("answer", JSONB(), nullable=False),
        sa.CheckConstraint("sequence > 0", name="ck_fa_inquiry_sequence"),
        sa.UniqueConstraint("thread_id", "sequence", name="uq_fa_inquiry_turn"),
        schema="production",
    )


def downgrade() -> None:
    op.drop_table("fa_inquiry_turns", schema="production")
    op.drop_table("fa_inquiry_threads", schema="production")
