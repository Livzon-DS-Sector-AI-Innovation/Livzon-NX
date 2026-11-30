import importlib.util
from pathlib import Path
from unittest.mock import Mock

from sqlalchemy import inspect


def test_archive_migration_preserves_old_business_records(monkeypatch):
    path = (
        Path(__file__).resolve().parents[2]
        / "alembic/versions/3b7f1a2c5e40_archive_legacy_agent.py"
    )
    spec = importlib.util.spec_from_file_location("agent_archive_migration", path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    operation = Mock()
    monkeypatch.setattr(migration, "op", operation)
    migration.upgrade()
    statements = [call.args[0] for call in operation.execute.call_args_list]
    assert len(statements) == 6
    assert all(
        statement.strip().startswith("UPDATE core.agent_") for statement in statements
    )
    assert any("legacy_effect_requires_review" in statement for statement in statements)
    migration.downgrade()
    assert operation.execute.call_count == len(statements)


async def test_write_pilot_migration_keeps_one_active_grant_per_scope(db_session):
    connection = await db_session.connection()
    table = "agent_write_pilot_grants"
    indexes = await connection.run_sync(
        lambda conn: inspect(conn).get_indexes(table, schema="core")
    )
    index = next(row for row in indexes if row["name"] == "uq_agent_write_pilot_active")
    assert index["unique"]
    assert index["column_names"] == [
        "tenant_id", "user_id", "operation", "department_id",
    ]
    assert "NOT is_deleted" in index["dialect_options"]["postgresql_where"]
