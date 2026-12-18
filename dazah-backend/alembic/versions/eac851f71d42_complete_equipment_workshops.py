"""补齐设备车间入口，保留已有车间编码和现场配置。"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert

from alembic import op

revision: str = "eac851f71d42"
down_revision: str = "3db04b72c161"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ADDITIONS = (
    ("201-2-dr", "201二车间（DR）"),
    ("power", "动力部"),
    ("wastewater", "污水车间"),
)
_MC_NAME = "201二车间（MC）"


def upgrade() -> None:
    shops = sa.Table(
        "workshops",
        sa.MetaData(),
        sa.Column("id", sa.Uuid),
        sa.Column("code", sa.String),
        sa.Column("name", sa.String),
        sa.Column("is_enabled", sa.Boolean),
        sa.Column("is_deleted", sa.Boolean),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
        schema="equipment",
    )
    existing = shops.alias("existing")

    # 只改旧版默认显示名。设备、巡检、检修和派单群仍使用原 201-2。
    op.execute(
        shops.update()
        .where(
            shops.c.code == "201-2",
            shops.c.name == "201二车间",
            shops.c.is_enabled.is_(True),
            shops.c.is_deleted.is_(False),
            ~sa.exists().where(
                existing.c.name == _MC_NAME, existing.c.is_deleted.is_(False)
            ),
        )
        .values(name=_MC_NAME, updated_at=sa.func.now())
    )

    # 已停用、软删除的编码不重新启用，现场用其他编码登记的同名车间不重复创建。
    for code, name in _ADDITIONS:
        missing = ~sa.exists().where(
            (shops.c.code == code)
            | ((shops.c.name == name) & shops.c.is_deleted.is_(False))
        )
        op.execute(
            insert(shops)
            .from_select(
                ["id", "code", "name"],
                sa.select(
                    sa.func.gen_random_uuid(), sa.literal(code), sa.literal(name)
                ).where(missing),
            )
            .on_conflict_do_nothing(
                index_elements=[shops.c.code], index_where=sa.text("is_deleted = false")
            )
        )


def downgrade() -> None:
    # 旧程序兼容这些车间。无法区分现场原有记录和迁移新增记录，回退时保留。
    pass
