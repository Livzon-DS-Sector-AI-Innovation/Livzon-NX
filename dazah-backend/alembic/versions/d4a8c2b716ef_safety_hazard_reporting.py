"""Safety hazard reporting and transactional Feishu delivery queue."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "d4a8c2b716ef"
down_revision = "c9e4a7b2d1f0"
branch_labels = None
depends_on = None


def _audit() -> list[sa.Column]:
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
        sa.Column(
            "is_deleted", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "hazard_flow_versions",
        *_audit(),
        sa.Column("version", sa.Integer(), unique=True, nullable=False),
        sa.Column("config", JSONB(), nullable=False),
        schema="safety",
    )
    op.create_table(
        "hazard_cases",
        *_audit(),
        sa.Column("source", sa.String(150), unique=True, nullable=False),
        sa.Column(
            "version",
            sa.Integer(),
            sa.ForeignKey("safety.hazard_flow_versions.version"),
            nullable=False,
        ),
        sa.Column("mode", sa.String(8), nullable=False),
        sa.Column("workshop", sa.String(80), nullable=False),
        sa.Column("phase", sa.String(16), nullable=False),
        sa.Column("state", JSONB(), nullable=False),
        schema="safety",
    )
    op.create_index(
        "ix_hazard_cases_workshop_created",
        "hazard_cases",
        ["workshop", "created_at"],
        schema="safety",
    )
    op.create_table(
        "hazard_dispatches",
        *_audit(),
        sa.Column(
            "case_id",
            sa.Uuid(),
            sa.ForeignKey("safety.hazard_cases.id"),
            nullable=False,
        ),
        sa.Column("recipient", sa.Uuid(), nullable=False),
        sa.Column("node", sa.String(48), nullable=False),
        sa.Column("title", sa.String(80), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("task", sa.Uuid()),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("message_id", sa.String(150), unique=True),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.Column("error", sa.String(160), nullable=False),
        schema="safety",
    )
    op.create_index(
        "ix_hazard_dispatches_status",
        "hazard_dispatches",
        ["status", "created_at"],
        schema="safety",
    )
    op.create_index(
        "ix_hazard_dispatches_case", "hazard_dispatches", ["case_id"], schema="safety"
    )
    op.create_table(
        "hazard_evidence",
        *_audit(),
        sa.Column(
            "dispatch_id",
            sa.Uuid(),
            sa.ForeignKey("safety.hazard_dispatches.id"),
            nullable=False,
        ),
        sa.Column("source", sa.String(150), unique=True, nullable=False),
        sa.Column("image", sa.LargeBinary(), nullable=False),
        schema="safety",
    )
    op.create_index(
        "ix_hazard_evidence_dispatch",
        "hazard_evidence",
        ["dispatch_id"],
        schema="safety",
    )


def downgrade() -> None:
    for table in (
        "hazard_evidence",
        "hazard_dispatches",
        "hazard_cases",
        "hazard_flow_versions",
    ):
        op.drop_table(table, schema="safety")
