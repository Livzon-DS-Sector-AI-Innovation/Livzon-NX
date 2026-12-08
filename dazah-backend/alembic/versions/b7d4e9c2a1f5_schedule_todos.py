"""schedule_todos

排产留痕三期"提示"所需的三处改动：

- 异常记录加 note_key：由待确认的减批备注登记而来时记下备注标识，
  同一条备注不再提示；记录作废后该备注重新出现；
- 排产变动加 dismissed_at / dismissed_by：排产员标记"不用处理"后不再提示补录；
- 新增 schedule_note_dismissals：被确认不用登记的减批备注。

Revision ID: b7d4e9c2a1f5
Revises: e5f3a7c9d1b2
Create Date: 2026-12-08 10:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b7d4e9c2a1f5"
down_revision: str | None = "e5f3a7c9d1b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA = "production"
_ANOMALY_TABLE = "schedule_anomaly_records"
_CHANGE_TABLE = "schedule_change_events"
_DISMISSAL_TABLE = "schedule_note_dismissals"
_DISMISSED_BY_FK = "fk_schedule_change_events_dismissed_by"


def upgrade() -> None:
    op.add_column(
        _ANOMALY_TABLE,
        sa.Column(
            "note_key",
            sa.String(length=64),
            nullable=True,
            comment=(
                "来源备注标识：由待确认的减批备注登记而来时记下，"
                "同一条备注不再提示；作废后该备注重新出现"
            ),
        ),
        schema=_SCHEMA,
    )
    op.create_index(
        "ix_schedule_anomaly_records_note_key",
        _ANOMALY_TABLE,
        ["note_key"],
        schema=_SCHEMA,
    )
    op.add_column(
        _CHANGE_TABLE,
        sa.Column(
            "dismissed_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment='标记"不用处理"的时间；非空表示这处变动不再提示补录',
        ),
        schema=_SCHEMA,
    )
    op.add_column(
        _CHANGE_TABLE,
        sa.Column("dismissed_by", sa.Uuid(), nullable=True, comment="标记人"),
        schema=_SCHEMA,
    )
    op.create_foreign_key(
        _DISMISSED_BY_FK,
        _CHANGE_TABLE,
        "users",
        ["dismissed_by"],
        ["id"],
        source_schema=_SCHEMA,
        referent_schema="identity",
    )
    op.create_table(
        _DISMISSAL_TABLE,
        sa.Column(
            "product_code",
            sa.String(length=32),
            server_default="FA",
            nullable=False,
            comment="产品代码（如 FA/MC/DR），备注按产品隔离",
        ),
        sa.Column(
            "note_key",
            sa.String(length=64),
            nullable=False,
            comment="被忽略的备注标识（产品 + 备注原文算出）",
        ),
        sa.Column(
            "note_text",
            sa.String(length=255),
            nullable=False,
            comment="被忽略的备注原文，供日后核对",
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column(
            "is_deleted", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        # 同一产品里一条备注只记一次忽略
        sa.UniqueConstraint(
            "product_code",
            "note_key",
            name="uq_schedule_note_dismissals_product_note",
        ),
        sa.ForeignKeyConstraint(["created_by"], ["identity.users.id"]),
        sa.ForeignKeyConstraint(["updated_by"], ["identity.users.id"]),
        sa.PrimaryKeyConstraint("id"),
        schema=_SCHEMA,
    )


def downgrade() -> None:
    # 忽略记录与处理标记只用于"不再提示"，降级即丢弃；异常记录与变动记录本身保留。
    op.drop_table(_DISMISSAL_TABLE, schema=_SCHEMA)
    op.drop_constraint(
        _DISMISSED_BY_FK, _CHANGE_TABLE, type_="foreignkey", schema=_SCHEMA
    )
    op.drop_column(_CHANGE_TABLE, "dismissed_by", schema=_SCHEMA)
    op.drop_column(_CHANGE_TABLE, "dismissed_at", schema=_SCHEMA)
    op.drop_index(
        "ix_schedule_anomaly_records_note_key", _ANOMALY_TABLE, schema=_SCHEMA
    )
    op.drop_column(_ANOMALY_TABLE, "note_key", schema=_SCHEMA)
