"""Store equipment downtime, confirmed batch impacts and archive revisions."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "824c3fe5d961"
down_revision = "3b842d6ce971"
branch_labels = None
depends_on = None


def audit_columns() -> list[sa.Column]:
    return [
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("identity.users.id")),
        sa.Column("updated_by", sa.Uuid(), sa.ForeignKey("identity.users.id")),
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
        sa.Column("is_deleted", sa.Boolean(), server_default="false", nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        "downtime_events",
        *audit_columns(),
        sa.Column(
            "equipment_id",
            sa.Uuid(),
            sa.ForeignKey("equipment.equipments.id"),
            nullable=False,
        ),
        sa.Column("workshop_code", sa.String(10), nullable=False),
        sa.Column("equipment_name", sa.String(200), nullable=False),
        sa.Column("repair_id", sa.Uuid()),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True)),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "ended_at IS NULL OR ended_at > started_at", name="ck_downtime_interval"
        ),
        schema="equipment",
    )
    op.create_index(
        "ix_downtime_workshop_started",
        "downtime_events",
        ["workshop_code", "started_at"],
        schema="equipment",
    )
    op.create_table(
        "downtime_impacts",
        *audit_columns(),
        sa.Column(
            "event_id",
            sa.Uuid(),
            sa.ForeignKey("equipment.downtime_events.id"),
            nullable=False,
        ),
        sa.Column("product", sa.String(8), nullable=False),
        sa.Column("batch_no", sa.String(64), nullable=False),
        sa.Column("outcome", sa.String(12), nullable=False),
        sa.Column("note", sa.String(500), nullable=False),
        sa.Column("loss_kg", sa.Float()),
        sa.Column("loss_confirmed_at", sa.DateTime(timezone=True)),
        sa.Column("confirmed_by", sa.String(160), nullable=False),
        sa.CheckConstraint(
            "loss_kg IS NULL OR loss_kg >= 0", name="ck_downtime_loss_amount"
        ),
        sa.CheckConstraint(
            "outcome IN ('delayed','moved','reduced','cancelled','none')",
            name="ck_downtime_outcome",
        ),
        schema="equipment",
    )
    op.create_index(
        "uq_downtime_impact",
        "downtime_impacts",
        ["event_id", "product", "batch_no"],
        unique=True,
        schema="equipment",
    )
    op.create_index(
        "uq_downtime_confirmed_loss",
        "downtime_impacts",
        ["product", "batch_no"],
        unique=True,
        postgresql_where=sa.text("loss_kg > 0 AND is_deleted = false"),
        schema="equipment",
    )
    op.create_index(
        "ix_downtime_impact_batch",
        "downtime_impacts",
        ["product", "batch_no"],
        schema="equipment",
    )
    op.create_table(
        "batch_archive_versions",
        *audit_columns(),
        sa.Column("product", sa.String(8), nullable=False),
        sa.Column("batch_no", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("content", JSONB(), nullable=False),
        sa.Column("author", sa.String(160), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("missing_reason", sa.String(500), nullable=False),
        sa.UniqueConstraint(
            "product", "batch_no", "version", name="uq_batch_archive_version"
        ),
        schema="production",
    )


def downgrade() -> None:
    op.drop_table("batch_archive_versions", schema="production")
    op.drop_table("downtime_impacts", schema="equipment")
    op.drop_table("downtime_events", schema="equipment")
