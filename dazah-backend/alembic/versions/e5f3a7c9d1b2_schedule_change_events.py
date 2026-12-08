"""schedule_change_events

新增排产变动记录表：每次上传 / 同步排产表时，把新旧存档的安排逐项比对，
记下少了 / 挪了 / 加了哪些批，供按日期汇总提示补录原因。

Revision ID: e5f3a7c9d1b2
Revises: c8d2f4a6b1e3
Create Date: 2026-12-07 15:20:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e5f3a7c9d1b2"
down_revision: str | None = "c8d2f4a6b1e3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA = "production"
_TABLE = "schedule_change_events"


def upgrade() -> None:
    op.execute(f"CREATE SCHEMA IF NOT EXISTS {_SCHEMA}")
    op.create_table(
        _TABLE,
        sa.Column(
            "product_code",
            sa.String(length=32),
            server_default="FA",
            nullable=False,
            comment="产品代码（如 FA/MC/DR），变动按产品隔离",
        ),
        sa.Column(
            "event_date",
            sa.Date(),
            nullable=False,
            comment="变动涉及的日期：减批/调整取原安排日期，加批取新安排日期",
        ),
        sa.Column(
            "stage",
            sa.String(length=16),
            nullable=False,
            comment=(
                "阶段：seed（种子）/seed2（二级种子）/ferment（发酵）"
                "/turn（倒罐）/dump（放罐）"
            ),
        ),
        sa.Column(
            "batch_no",
            sa.String(length=64),
            nullable=False,
            comment="批号",
        ),
        sa.Column(
            "tank_no",
            sa.String(length=64),
            nullable=True,
            comment="原安排罐号",
        ),
        sa.Column(
            "change_kind",
            sa.String(length=16),
            nullable=False,
            comment="变动类型：removed（减批）/added（加批）/moved（调整时间或罐号）",
        ),
        sa.Column(
            "new_tank_no",
            sa.String(length=64),
            nullable=True,
            comment="调整后的罐号（仅调整有值）",
        ),
        sa.Column(
            "old_at",
            sa.DateTime(),
            nullable=True,
            comment="原安排时刻（排产表上的北京时间）",
        ),
        sa.Column(
            "new_at",
            sa.DateTime(),
            nullable=True,
            comment="新安排时刻（排产表上的北京时间）",
        ),
        sa.Column(
            "source_archive_id",
            sa.Uuid(),
            nullable=False,
            comment="产生该变动的新存档",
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
        # 产生该变动的存档被物理删除时，其变动记录一并删除（存档平时只做软删除）
        sa.ForeignKeyConstraint(
            ["source_archive_id"],
            [f"{_SCHEMA}.schedule_excel_archives.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["created_by"], ["identity.users.id"]),
        sa.ForeignKeyConstraint(["updated_by"], ["identity.users.id"]),
        sa.PrimaryKeyConstraint("id"),
        schema=_SCHEMA,
    )
    op.create_index(
        "ix_schedule_change_events_product_date",
        _TABLE,
        ["product_code", "event_date"],
        schema=_SCHEMA,
    )


def downgrade() -> None:
    # 变动记录只用于事后追查，降级时随表删除，不保留数据。
    op.drop_index(
        "ix_schedule_change_events_product_date",
        table_name=_TABLE,
        schema=_SCHEMA,
    )
    op.drop_table(_TABLE, schema=_SCHEMA)
