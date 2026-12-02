"""Restore completed status for live tasks with a published audit report."""

from alembic import op

revision = "d46ea2319bf0"
down_revision = "bc39f28d4051"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE registration.validation_audit_tasks AS task
        SET status = 'completed'
        WHERE NOT task.is_deleted AND task.status <> 'completed'
          AND EXISTS (
              SELECT 1
              FROM registration.validation_audit_reports AS report
              WHERE report.task_id = task.id AND NOT report.is_deleted
          )
        """
    )


def downgrade() -> None:
    # The previous transient status cannot be inferred from a completed task.
    pass
