"""replace fa decolor centrifuge ledger columns

Revision ID: d4e7a1c9b3f6
Revises: f3a91c7d84e2
Create Date: 2026-12-04 15:20:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d4e7a1c9b3f6"
down_revision: str | None = "f3a91c7d84e2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA = "production"
_TABLE = "fa_decolor_centrifuge_records"


def _current_columns() -> tuple[sa.Column, ...]:
    """飞书「脱色离心台账」现行栏目，与 fa_feishu_scheduler 的同步列一一对应。"""
    return (
        sa.Column("进料体积（kl）", sa.Float(), nullable=True),
        sa.Column("出料体积（kl）", sa.Float(), nullable=True),
        sa.Column("顶洗时长（min）", sa.Float(), nullable=True),
        sa.Column("甩料车数", sa.Float(), nullable=True),
        sa.Column("水分（%）", sa.Float(), nullable=True),
        sa.Column("体积（kl）", sa.Float(), nullable=True),
        sa.Column("炭脱PH", sa.Float(), nullable=True),
        sa.Column("炭前真实含量（g/L）", sa.Float(), nullable=True),
        sa.Column("炭前总量", sa.Float(), nullable=True),
        sa.Column("活性炭用量（kg)", sa.Float(), nullable=True),
        sa.Column("活性炭品牌", sa.String(length=64), nullable=True),
        sa.Column("炭后真实含量(g/L）", sa.Float(), nullable=True),
        sa.Column("透光（%）", sa.Float(), nullable=True),
        sa.Column("亚硫酸氢钠（kg）", sa.Float(), nullable=True),
        sa.Column("顶洗时长（min)2", sa.Float(), nullable=True),
        sa.Column("收率", sa.String(length=32), nullable=True),
        sa.Column("二次离心_批号", sa.String(length=64), nullable=True),
        sa.Column("二次离心_甩料车数", sa.Float(), nullable=True),
        sa.Column("二次离心_顶洗次数", sa.Float(), nullable=True),
    )


def _legacy_columns() -> tuple[sa.Column, ...]:
    """2026-08 建表时的旧栏目；同步与页面查询已不再读写。"""
    return (
        sa.Column("体积（kl）", sa.Float(), nullable=True),
        sa.Column("含量（g/L）", sa.Float(), nullable=True),
        sa.Column("电导（us/cm)", sa.Float(), nullable=True),
        sa.Column("掺后电导碳脱（us/cm)", sa.Float(), nullable=True),
        sa.Column("混合含量(g/L）", sa.Float(), nullable=True),
        sa.Column("体积（kl）2", sa.Float(), nullable=True),
        sa.Column("含量（g/L）2", sa.Float(), nullable=True),
        sa.Column("电导（us/cm)2", sa.Float(), nullable=True),
        sa.Column("活性炭用量（kg)", sa.Float(), nullable=True),
        sa.Column("炭后含量(g/L）", sa.Float(), nullable=True),
        sa.Column("湿重(kg）", sa.Float(), nullable=True),
        sa.Column("含量", sa.Float(), nullable=True),
        sa.Column("产品量(kg）", sa.Float(), nullable=True),
        sa.Column("损失收率", sa.String(length=32), nullable=True),
        sa.Column("备注", sa.String(length=64), nullable=True),
    )


# 新旧同名且类型一致的栏目（活性炭用量、体积）沿用原列，不参与增删；
# 该表每轮同步整表重写，沿用的列随即承载新栏目的数据
_SHARED_NAMES = {column.name for column in _current_columns()} & {
    column.name for column in _legacy_columns()
}


def upgrade() -> None:
    for column in _current_columns():
        if column.name not in _SHARED_NAMES:
            op.add_column(_TABLE, column, schema=_SCHEMA)
    for column in _legacy_columns():
        if column.name not in _SHARED_NAMES:
            op.drop_column(_TABLE, column.name, schema=_SCHEMA)


def downgrade() -> None:
    """恢复 2026-08 的栏目结构；升级时移除的旧列数据不会找回。"""
    for column in _legacy_columns():
        if column.name not in _SHARED_NAMES:
            op.add_column(_TABLE, column, schema=_SCHEMA)
    for column in _current_columns():
        if column.name not in _SHARED_NAMES:
            op.drop_column(_TABLE, column.name, schema=_SCHEMA)
