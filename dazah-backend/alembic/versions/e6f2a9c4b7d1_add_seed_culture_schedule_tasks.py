"""add_seed_culture_schedule_tasks

Revision ID: e6f2a9c4b7d1
Revises: 7e4db8c2a901
Create Date: 2026-11-30 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e6f2a9c4b7d1"
down_revision: str | None = "7e4db8c2a901"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "seed_culture_schedule_tasks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("product_name", sa.String(64), nullable=False, comment="产品名称"),
        sa.Column("task_date", sa.Date, nullable=False, comment="任务日期"),
        sa.Column("task_type", sa.String(24), nullable=False, comment="任务类型"),
        sa.Column("label", sa.String(32), nullable=False, comment="任务展示名"),
        sa.Column("batch_no", sa.String(64), nullable=False, comment="批次编号"),
        sa.Column(
            "done",
            sa.Boolean,
            nullable=False,
            server_default="false",
            comment="完成勾选",
        ),
        sa.Column(
            "source_archive_id",
            UUID(as_uuid=True),
            nullable=True,
            comment="来源排产归档",
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()
        ),
        sa.Column("created_by", UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by", UUID(as_uuid=True), nullable=True),
        sa.Column("is_deleted", sa.Boolean, server_default="false"),
        sa.ForeignKeyConstraint(
            ["source_archive_id"],
            ["production.schedule_excel_archives.id"],
            name="fk_seed_sched_tasks_archive",
        ),
        sa.ForeignKeyConstraint(["created_by"], ["identity.users.id"]),
        sa.ForeignKeyConstraint(["updated_by"], ["identity.users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "product_name",
            "task_date",
            "task_type",
            "batch_no",
            name="uq_seed_sched_tasks_date_type_batch",
        ),
        schema="production",
    )
    op.create_index(
        "ix_seed_sched_tasks_product_date",
        "seed_culture_schedule_tasks",
        ["product_name", "task_date"],
        schema="production",
    )


def downgrade() -> None:
    op.drop_index(
        "ix_seed_sched_tasks_product_date",
        table_name="seed_culture_schedule_tasks",
        schema="production",
    )
    op.drop_table("seed_culture_schedule_tasks", schema="production")
