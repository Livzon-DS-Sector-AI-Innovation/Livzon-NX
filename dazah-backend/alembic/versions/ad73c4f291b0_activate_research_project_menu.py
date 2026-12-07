"""Make the implemented research project ledger available for page grants."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "ad73c4f291b0"
down_revision: str = "5782405bdc8b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    menus = sa.Table(
        "menus",
        sa.MetaData(),
        sa.Column("key", sa.String),
        sa.Column("name", sa.String),
        sa.Column("type", sa.String),
        sa.Column("route_path", sa.String),
        sa.Column("status", sa.String),
        sa.Column("is_deleted", sa.Boolean),
        sa.Column("created_at", sa.DateTime(timezone=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
        sa.Column("created_by", sa.Uuid),
        sa.Column("updated_by", sa.Uuid),
        schema="identity",
    )
    op.execute(
        menus.update()
        .where(
            menus.c.key == "rd:projects",
            menus.c.name == "研发项目（开发中）",
            menus.c.type == "menu",
            menus.c.route_path == "/rd/projects",
            menus.c.status == "disabled",
            menus.c.is_deleted.is_(False),
            menus.c.created_by.is_(None),
            menus.c.updated_by.is_(None),
            menus.c.created_at == menus.c.updated_at,
        )
        .values(name="研发项目", status="active", updated_at=sa.func.now())
    )


def downgrade() -> None:
    # Keep any later administrator decisions. Previous application code does
    # not register this page in its permission catalog.
    pass
