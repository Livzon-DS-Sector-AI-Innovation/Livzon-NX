"""设备 201 二车间 MC 独立编码，保留车间 ID 及全部业务关联。"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "8b3c2ea5d714"
down_revision: str = "eac851f71d42"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_WORKSHOP_TABLES = (
    "downtime_events",
    "equipment_ledger_archives",
    "equipment_personnel",
    "equipments",
    "inspection_feishu_config",
    "inspection_feishu_devices",
    "inspection_feishu_records",
    "inspection_feishu_sync_state",
    "repair_feishu_config",
    "repair_knowledge_cases",
    "repair_records",
    "repair_sync_state",
    "spare_parts",
)
_PAGES = (
    "equipment:summary",
    "equipment:inspection",
    "equipment:maintenance",
    "equipment:assets",
)


def _rename_codes(db: sa.Connection, old: str, new: str) -> None:
    registry = sa.Table(
        "workshops",
        sa.MetaData(),
        sa.Column("code", sa.String),
        sa.Column("name", sa.String),
        sa.Column("is_deleted", sa.Boolean),
        schema="equipment",
    )
    shops = dict(
        db.execute(
            sa.select(registry.c.code, registry.c.name)
            .where(registry.c.code.in_((old, new)), registry.c.is_deleted.is_(False))
            .with_for_update()
        )
        .tuples()
        .all()
    )
    if old not in shops:
        return
    if new in shops or shops[old] not in {
        "201二车间（MC）",
        "201二车间(MC)",
        "201二车间",
    }:
        raise RuntimeError("请先核对设备车间 201-2 和 201-2-mc 的归属，不能自动合并。")

    # 同一事务内只改标识。其他车间、生产批次归属和历史归档原文均保留。
    for name in _WORKSHOP_TABLES:
        table = sa.Table(
            name,
            sa.MetaData(),
            sa.Column("workshop_code", sa.String),
            schema="equipment",
        )
        if db.scalar(sa.select(sa.exists().where(table.c.workshop_code == new))):
            raise RuntimeError(f"设备车间 {new} 在 {name} 已有关联，不能合并。")
        db.execute(
            table.update().where(table.c.workshop_code == old).values(workshop_code=new)
        )

    for name in ("source_sync_policies", "source_sync_logs"):
        source = sa.Table(
            name, sa.MetaData(), sa.Column("source", sa.String), schema="core"
        )
        for group in ("inspection", "maintenance"):
            prefix = f"equipment:{group}:"
            if db.scalar(sa.select(sa.exists().where(source.c.source == prefix + new))):
                raise RuntimeError(f"设备车间 {new} 在 {name} 已有同步记录，不能合并。")
            db.execute(
                source.update()
                .where(source.c.source == prefix + old)
                .values(source=prefix + new)
            )

    for schema, name, key in (
        ("equipment", "repair_summary_settings", "workshops"),
        ("identity", "role_page_grants", "visible_sections"),
        ("identity", "user_page_grants", "visible_sections"),
    ):
        table = sa.Table(
            name,
            sa.MetaData(),
            sa.Column("id", sa.Uuid),
            sa.Column(key, JSONB),
            schema=schema,
        )
        codes = table.c[key]
        statement = sa.select(table.c.id, codes).where(codes.contains([old]))
        if schema == "identity":
            table.append_column(sa.Column("page_key", sa.String))
            statement = statement.where(table.c.page_key.in_(_PAGES))
        for row_id, values in db.execute(statement.with_for_update()):
            updated = list(
                dict.fromkeys(new if code == old else code for code in values)
            )
            db.execute(
                table.update().where(table.c.id == row_id).values({key: updated})
            )

    db.execute(
        registry.update()
        .where(registry.c.code == old, registry.c.is_deleted.is_(False))
        .values(code=new)
    )


def upgrade() -> None:
    _rename_codes(op.get_bind(), "201-2", "201-2-mc")


def downgrade() -> None:
    _rename_codes(op.get_bind(), "201-2-mc", "201-2")
