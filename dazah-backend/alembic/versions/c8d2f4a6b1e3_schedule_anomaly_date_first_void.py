"""schedule_anomaly_date_first_void

排产异常记录改为按发生日期登记：批号改为选填，新增阶段（选填）、作废时间与
作废原因。作废不是删除，记录保留，供事后追查"为什么和排产不一样"。

Revision ID: c8d2f4a6b1e3
Revises: d4e7a1c9b3f6
Create Date: 2026-12-07 13:45:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c8d2f4a6b1e3"
down_revision: str | None = "d4e7a1c9b3f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA = "production"
_TABLE = "schedule_anomaly_records"


def upgrade() -> None:
    op.alter_column(
        _TABLE,
        "batch_no",
        existing_type=sa.String(length=64),
        existing_nullable=False,
        nullable=True,
        comment="批号（选填）",
        schema=_SCHEMA,
    )
    op.add_column(
        _TABLE,
        sa.Column(
            "stage",
            sa.String(length=16),
            nullable=True,
            comment="异常所在阶段（选填）：seed/ferment/turn/dump",
        ),
        schema=_SCHEMA,
    )
    op.add_column(
        _TABLE,
        sa.Column(
            "voided_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="作废时间；非空表示该记录已作废（作废人为 updated_by）",
        ),
        schema=_SCHEMA,
    )
    op.add_column(
        _TABLE,
        sa.Column(
            "void_reason",
            sa.String(length=255),
            nullable=True,
            comment="作废原因（作废时必填）",
        ),
        schema=_SCHEMA,
    )


def downgrade() -> None:
    # 旧版本要求批号非空：按日期登记、未填批号的记录回填为空串以保留数据。
    # 已作废记录同样保留，降级后会按普通记录显示。
    op.execute(
        f"UPDATE {_SCHEMA}.{_TABLE} SET batch_no = '' WHERE batch_no IS NULL"
    )
    op.drop_column(_TABLE, "void_reason", schema=_SCHEMA)
    op.drop_column(_TABLE, "voided_at", schema=_SCHEMA)
    op.drop_column(_TABLE, "stage", schema=_SCHEMA)
    op.alter_column(
        _TABLE,
        "batch_no",
        existing_type=sa.String(length=64),
        existing_nullable=True,
        nullable=False,
        comment="批号（手填）",
        schema=_SCHEMA,
    )
