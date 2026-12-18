import importlib.util
from pathlib import Path
from unittest.mock import Mock

from alembic.script import ScriptDirectory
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


def test_merged_revision_can_upgrade_from_either_parent():
    directory = ScriptDirectory(str(Path(__file__).resolve().parents[2] / "alembic"))
    merge_id = "7e4db8c2a901"
    agent_head = "4c8e2b9d6a51"
    main_head = "c9d4e7f2a8b1"
    merge = directory.get_revision(merge_id)
    assert merge is not None
    assert merge.down_revision == (agent_head, main_head)

    for current, other in ((agent_head, main_head), (main_head, agent_head)):
        pending = {
            revision.revision
            for revision in directory.iterate_revisions(
                merge_id, current, implicit_base=True
            )
        }
        assert {merge_id, other} <= pending
        assert current not in pending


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


async def test_inbox_migration_has_unique_recipient_source_key(db_session):
    connection = await db_session.connection()
    constraints = await connection.run_sync(
        lambda conn: inspect(conn).get_unique_constraints(
            "agent_inbox_items", schema="core",
        )
    )
    key = next(item for item in constraints if item["name"] == "uq_agent_inbox_source")
    assert key["column_names"] == [
        "tenant_id", "user_id", "kind", "source_key",
    ]
