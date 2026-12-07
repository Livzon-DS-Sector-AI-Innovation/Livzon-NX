"""Reconcile retired workbench menus and activate the released notice menu."""

import sqlalchemy as sa

from alembic import op

revision = "2d6f4a8c1b73"
down_revision = "7a92d071c6e5"
branch_labels = None
depends_on = None

_OLD_WORKSHOPS = (
    "101-1", "101-2", "102-1", "102-2", "103", "201-1", "201-2", "201-3", "203"
)
_OLD_FEATURES = ("assets", "inspection", "maintenance", "personnel", "spare-parts")
_RETIRED_MENUS = (
    ("energy:overview", "/energy"),
    ("energy:alerts", "/energy/alerts"),
    ("energy:collect-logs", "/energy/collect-logs"),
    ("energy:devices", "/energy/devices"),
    ("energy:history:data", "/energy/data"),
    ("energy:history:feishu-config", "/energy/feishu-config"),
    ("energy:history:sources", "/energy/sources"),
    ("energy:history:sync-runs", "/energy/sync-runs"),
    ("equipment:console", "/equipment"),
    ("equipment:feishu-config", "/equipment/feishu-config"),
    ("equipment:personnel", "/equipment/personnel"),
    ("equipment:spare-parts", "/equipment/spare-parts"),
    ("equipment:stats", "/equipment/stats"),
    ("equipment:workshop-admin", "/equipment/workshop-admin"),
    *(
        (f"equipment:workshop-{code}:{feature}-{code}", f"/equipment/{feature}/{code}")
        for code in _OLD_WORKSHOPS
        for feature in _OLD_FEATURES
    ),
)


def upgrade() -> None:
    menus = sa.Table(
        "menus",
        sa.MetaData(),
        sa.Column("key", sa.String),
        sa.Column("name", sa.String),
        sa.Column("route_path", sa.String),
        sa.Column("status", sa.String),
        sa.Column("type", sa.String),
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
            sa.tuple_(menus.c.key, menus.c.route_path).in_(_RETIRED_MENUS),
            menus.c.status == "active",
            menus.c.type == "menu",
            menus.c.is_deleted.is_(False),
        )
        .values(status="disabled", updated_at=sa.func.now())
    )
    op.execute(
        menus.update()
        .where(
            menus.c.key == "admin:notice",
            menus.c.route_path == "/admin/notice",
            menus.c.name == "公告通知（开发中）",
            menus.c.status == "disabled",
            menus.c.type == "menu",
            menus.c.is_deleted.is_(False),
            menus.c.created_by.is_(None),
            menus.c.updated_by.is_(None),
            menus.c.created_at == menus.c.updated_at,
        )
        .values(name="公告通知", status="active", updated_at=sa.func.now())
    )


def downgrade() -> None:
    # Preserve retirement and any subsequent administrative menu decisions.
    pass
