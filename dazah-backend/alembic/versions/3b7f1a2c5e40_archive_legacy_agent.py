"""Invalidate legacy Agent grants and preserve historical records.

Revision ID: 3b7f1a2c5e40
Revises: 2a6f0e8c1d34
"""

from alembic import op

revision = "3b7f1a2c5e40"
down_revision = "2a6f0e8c1d34"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        UPDATE core.agent_confirmations SET status = 'cancelled', updated_at = now()
        WHERE status = 'pending' AND NOT is_deleted
    """)
    op.execute("""
        UPDATE core.agent_automation_grants SET status = 'revoked', revoked_at = now()
        WHERE status = 'active' AND NOT is_deleted
    """)
    op.execute("""
        UPDATE core.agent_automations SET status = 'paused', updated_at = now()
        WHERE status = 'enabled' AND NOT is_deleted
    """)
    op.execute("""
        UPDATE core.agent_automation_runs
        SET status = CASE WHEN status = 'running' THEN 'failed' ELSE 'cancelled' END,
            error_code = CASE WHEN status = 'running'
                THEN 'legacy_effect_requires_review' ELSE 'legacy_runtime_retired' END,
            error_message = CASE WHEN status = 'running'
                THEN '旧任务执行结果需人工核对' ELSE '旧任务已归档' END,
            finished_at = now(), retry_at = NULL, resume_at = NULL
        WHERE status IN ('queued', 'running', 'waiting') AND NOT is_deleted
    """)
    op.execute("""
        UPDATE core.agent_workflow_runs
        SET status = 'cancelled',
            error_message = '旧任务已归档，请核对已提交的业务动作',
            finished_at = now()
        WHERE status IN ('pending', 'running', 'waiting_confirmation')
          AND NOT is_deleted
    """)
    op.execute("""
        UPDATE core.agent_push_deliveries
        SET status = 'suppressed',
            last_error_message = '旧飞书投递已归档，请核对外部结果'
        WHERE status IN ('pending', 'sending', 'sent', 'failed') AND NOT is_deleted
    """)


def downgrade() -> None:
    # A schema rollback cannot reinstate expired or revoked user authorization.
    pass
