from pathlib import Path

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, inspect
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.mark.asyncio
async def test_issue_version_migration_round_trip_rolls_back(
    db_session: AsyncSession,
) -> None:
    config = Config(str(Path(__file__).resolve().parents[3] / "alembic.ini"))
    revision = ScriptDirectory.from_config(config).get_revision("bc39f28d4051")
    assert revision is not None

    def exercise(connection: Connection) -> None:
        def columns(table: str) -> dict:
            return {
                item["name"]: item
                for item in inspect(connection).get_columns(
                    table, schema="registration"
                )
            }

        issue_table = "validation_audit_issues"
        report_table = "validation_audit_reports"
        with Operations.context(MigrationContext.configure(connection)):
            revision.module.downgrade()
            assert "report_id" not in columns(issue_table)
            assert "issues_recorded" not in columns(report_table)
            revision.module.upgrade()

        assert columns(issue_table)["report_id"]["nullable"] is True
        marker = columns(report_table)["issues_recorded"]
        assert marker["nullable"] is False
        assert marker["default"] == "false"
        foreign_keys = inspect(connection).get_foreign_keys(
            issue_table, schema="registration"
        )
        assert any(
            item["constrained_columns"] == ["report_id"]
            and item["referred_schema"] == "registration"
            and item["referred_table"] == report_table
            and item["referred_columns"] == ["id"]
            for item in foreign_keys
        )

    connection = await db_session.connection()
    migration = await connection.begin_nested()
    try:
        await connection.run_sync(exercise)
    finally:
        await migration.rollback()
