"""Disable the retired standalone energy entry menu."""

import sqlalchemy as sa

from alembic import op

revision = "4a78c37fb128"
down_revision = "2d6f4a8c1b73"
branch_labels = None
depends_on = None


def upgrade() -> None:
    menus = sa.Table(
        "menus",
        sa.MetaData(),
        sa.Column("key", sa.String),
        sa.Column("route_path", sa.String),
        sa.Column("type", sa.String),
        sa.Column("status", sa.String),
        sa.Column("is_deleted", sa.Boolean),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
        schema="identity",
    )
    op.execute(
        menus.update()
        .where(
            menus.c.key == "energy:entry",
            menus.c.route_path == "/energy/entry",
            menus.c.type == "menu",
            menus.c.status == "active",
            menus.c.is_deleted.is_(False),
        )
        .values(status="disabled", updated_at=sa.func.now())
    )


def downgrade() -> None:
    # The retired key remains unavailable and is never promoted to reports.
    pass
