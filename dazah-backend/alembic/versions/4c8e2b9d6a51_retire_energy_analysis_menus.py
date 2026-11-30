"""Disable the removed energy analysis and data quality menu entries."""

import sqlalchemy as sa

from alembic import op

revision = "4c8e2b9d6a51"
down_revision = "5d82f7ca9b41"
branch_labels = None
depends_on = None


def upgrade() -> None:
    menus = sa.table(
        "menus",
        sa.column("key", sa.String),
        sa.column("route_path", sa.String),
        sa.column("status", sa.String),
        sa.column("is_deleted", sa.Boolean),
        sa.column("updated_at", sa.DateTime(timezone=True)),
        schema="identity",
    )
    for key, path in (
        ("energy:analysis", "/energy/analysis"),
        ("energy:data-quality", "/energy/data-quality"),
    ):
        op.execute(
            menus.update()
            .where(
                menus.c.key == key,
                menus.c.route_path == path,
                menus.c.status == "active",
                menus.c.is_deleted.is_(False),
            )
            .values(status="disabled", updated_at=sa.func.now())
        )


def downgrade() -> None:
    # The page identities stay retired in the permission lifecycle ledger.
    pass
