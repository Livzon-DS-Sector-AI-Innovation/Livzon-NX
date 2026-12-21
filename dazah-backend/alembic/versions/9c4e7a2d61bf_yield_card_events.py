"""保留产量填报、提醒、补发和失效事件，不重写现有绑定。"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "9c4e7a2d61bf"
down_revision: str = "8b3c2ea5d714"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "yield_card_events",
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
        sa.Column(
            "is_deleted", sa.Boolean(), server_default=sa.false(), nullable=False
        ),
        sa.Column("product", sa.String(8), nullable=False),
        sa.Column("batch", sa.String(64), nullable=False),
        sa.Column("planned_at", sa.DateTime(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("environment", sa.String(24), nullable=False),
        sa.Column("note", sa.String(500), nullable=False),
        sa.Column("actor", sa.String(255), nullable=False),
        sa.Column("tank", sa.String(128), nullable=False),
        schema="production",
    )
    for name, cols in (
        ("batch", ["product", "batch", "occurred_at"]),
        ("product", ["product", "occurred_at"]),
    ):
        op.create_index(
            f"ix_yield_event_{name}", "yield_card_events", cols, schema="production"
        )


def downgrade() -> None:
    op.drop_table("yield_card_events", schema="production")
