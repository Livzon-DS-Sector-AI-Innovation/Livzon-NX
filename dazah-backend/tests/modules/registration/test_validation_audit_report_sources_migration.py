from pathlib import Path

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, inspect
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.mark.asyncio
async def test_report_sources_migration_round_trip_rolls_back(
    db_session: AsyncSession,
) -> None:
    config = Config(str(Path(__file__).resolve().parents[3] / "alembic.ini"))
    revision = ScriptDirectory.from_config(config).get_revision("e74c1f904ab7")
    assert revision is not None

    def exercise(connection: Connection) -> None:
        def columns():
            return {
                item["name"]: item
                for item in inspect(connection).get_columns(
                    "validation_audit_reports", schema="registration"
                )
            }

        original = columns()
        with Operations.context(MigrationContext.configure(connection)):
            revision.module.downgrade()
            assert set(columns()) == original.keys() - {"source_files"}
            revision.module.upgrade()

        restored = columns()
        assert set(restored) == set(original)
        assert restored["source_files"]["nullable"] is True
        assert isinstance(restored["source_files"]["type"], JSONB)

    connection = await db_session.connection()
    migration = await connection.begin_nested()
    try:
        await connection.run_sync(exercise)
    finally:
        await migration.rollback()
