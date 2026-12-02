from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.registration.models.validation_audit import (
    ValidationAuditReport,
    ValidationAuditTask,
)


@pytest.mark.asyncio
async def test_status_migration_restores_only_live_published_tasks(
    db_session: AsyncSession,
) -> None:
    config = Config(str(Path(__file__).resolve().parents[3] / "alembic.ini"))
    revision = ScriptDirectory.from_config(config).get_revision("d46ea2319bf0")
    assert revision is not None

    cases = (
        ("uploaded", False, False, "completed"),
        ("failed", False, False, "completed"),
        ("completed", False, False, "completed"),
        ("draft", False, None, "draft"),
        ("uploaded", False, True, "uploaded"),
        ("uploaded", True, False, "uploaded"),
    )
    tasks = [
        ValidationAuditTask(
            task_name="审核状态迁移",
            product_name="产品",
            method_name="方法",
            source_company="公司",
            audit_mode="protocol",
            status=status,
            is_deleted=task_deleted,
            conclusion="pass" if report_deleted is False else None,
            updated_at=datetime(2024, 1, 1, tzinfo=UTC),
        )
        for status, task_deleted, report_deleted, _expected in cases
    ]
    db_session.add_all(tasks)
    await db_session.flush()
    db_session.add_all(
        ValidationAuditReport(
            task_id=str(task.id),
            report_title="已记录报告",
            report_markdown="# 审核报告",
            version=1,
            is_deleted=report_deleted,
        )
        for task, (_, _, report_deleted, _) in zip(tasks, cases, strict=True)
        if report_deleted is not None
    )
    await db_session.flush()

    expected = {
        task.id: (case[3], task.conclusion, task.updated_at)
        for task, case in zip(tasks, cases, strict=True)
    }

    def exercise(connection: Connection) -> None:
        def assert_statuses() -> None:
            rows = connection.execute(
                select(
                    ValidationAuditTask.id,
                    ValidationAuditTask.status,
                    ValidationAuditTask.conclusion,
                    ValidationAuditTask.updated_at,
                ).where(ValidationAuditTask.id.in_(expected))
            )
            assert {
                task_id: (status, conclusion, updated_at)
                for task_id, status, conclusion, updated_at in rows
            } == expected

        with Operations.context(MigrationContext.configure(connection)):
            revision.module.upgrade()
            assert_statuses()
            revision.module.downgrade()
            assert_statuses()
            revision.module.upgrade()
            assert_statuses()

    connection = await db_session.connection()
    savepoint = await connection.begin_nested()
    try:
        await connection.run_sync(exercise)
    finally:
        await savepoint.rollback()
