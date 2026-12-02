"""Keep validation audit issues attached to the report that published them."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "bc39f28d4051"
down_revision = "e74c1f904ab7"
branch_labels = None
depends_on = None

_SCHEMA = "registration"
_REPORTS = "validation_audit_reports"
_ISSUES = "validation_audit_issues"
_REPORT_FK = "fk_registration_validation_audit_issue_report_id"
_ISSUE_INDEX = "ix_validation_audit_issues_task_report_id"


def upgrade() -> None:
    op.add_column(
        _REPORTS,
        sa.Column(
            "issues_recorded", sa.Boolean(), server_default=sa.false(), nullable=False
        ),
        schema=_SCHEMA,
    )
    op.add_column(
        _ISSUES,
        sa.Column("report_id", postgresql.UUID(as_uuid=True), nullable=True),
        schema=_SCHEMA,
    )
    op.create_foreign_key(
        _REPORT_FK,
        _ISSUES,
        _REPORTS,
        ["report_id"],
        ["id"],
        source_schema=_SCHEMA,
        referent_schema=_SCHEMA,
    )
    op.create_index(_ISSUE_INDEX, _ISSUES, ["task_id", "report_id"], schema=_SCHEMA)


def downgrade() -> None:
    op.drop_index(_ISSUE_INDEX, table_name=_ISSUES, schema=_SCHEMA)
    op.drop_constraint(_REPORT_FK, _ISSUES, type_="foreignkey", schema=_SCHEMA)
    op.drop_column(_ISSUES, "report_id", schema=_SCHEMA)
    op.drop_column(_REPORTS, "issues_recorded", schema=_SCHEMA)
