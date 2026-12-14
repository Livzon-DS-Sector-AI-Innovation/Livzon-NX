"""Store original paper IPC photos by production batch and sheet.

Revision ID: 4c81d6f209e7
Revises: b3e9f1a5c7d2
"""

import sqlalchemy as sa

from alembic import op

revision = "4c81d6f209e7"
down_revision = "b3e9f1a5c7d2"
branch_labels = None
depends_on = None


def _base_columns() -> list[sa.Column]:
    return [
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("identity.users.id")),
        sa.Column("updated_by", sa.Uuid(), sa.ForeignKey("identity.users.id")),
        sa.Column("is_deleted", sa.Boolean(), server_default="false", nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        "ipc_photo_batches",
        *_base_columns(),
        sa.Column("product_code", sa.String(8), nullable=False),
        sa.Column("batch_no", sa.String(64), nullable=False),
        sa.Column(
            "last_uploaded_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("archived_at", sa.DateTime(timezone=True)),
        sa.Column("archived_by", sa.Uuid(), sa.ForeignKey("identity.users.id")),
        schema="production",
    )
    op.create_index(
        "uq_ipc_photo_batches_product_batch",
        "ipc_photo_batches",
        ["product_code", "batch_no"],
        unique=True,
        postgresql_where=sa.text("is_deleted = false"),
        schema="production",
    )
    op.create_table(
        "ipc_photo_versions",
        *_base_columns(),
        sa.Column(
            "batch_id",
            sa.Uuid(),
            sa.ForeignKey("production.ipc_photo_batches.id"),
            nullable=False,
        ),
        sa.Column("sheet_number", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("stage", sa.String(16), nullable=False),
        sa.Column("original_filename", sa.String(255), nullable=False),
        sa.Column("content_type", sa.String(32), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.CheckConstraint(
            "sheet_number > 0 AND version > 0", name="ck_ipc_photo_sequence"
        ),
        sa.CheckConstraint(
            "stage IN ('seed', 'fermentation', 'both')", name="ck_ipc_photo_stage"
        ),
        schema="production",
    )
    op.create_index(
        "uq_ipc_photo_versions_sheet_version",
        "ipc_photo_versions",
        ["batch_id", "sheet_number", "version"],
        unique=True,
        postgresql_where=sa.text("is_deleted = false"),
        schema="production",
    )
    op.create_index(
        "uq_ipc_photo_versions_sheet_digest",
        "ipc_photo_versions",
        ["batch_id", "sheet_number", "sha256"],
        unique=True,
        postgresql_where=sa.text("is_deleted = false"),
        schema="production",
    )


def downgrade() -> None:
    op.drop_table("ipc_photo_versions", schema="production")
    op.drop_table("ipc_photo_batches", schema="production")
