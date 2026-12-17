from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

MIGRATION_PATH = (
    Path(__file__).parents[2]
    / "alembic"
    / "versions"
    / "d3b7a9c1e5f2_add_agent_memory_governance.py"
)


def _load_migration(path: Path = MIGRATION_PATH) -> Any:
    spec = importlib.util.spec_from_file_location("agent_memory_migration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_encrypted_personal_memory_is_an_optional_additive_column(
    monkeypatch: Any,
) -> None:
    migration = _load_migration(
        MIGRATION_PATH.with_name("f2ac8619be47_add_encrypted_personal_agent_memory.py")
    )
    assert migration.down_revision == "b84c5e29a073"
    columns = []
    monkeypatch.setattr(
        migration.op,
        "add_column",
        lambda table, col, schema: columns.append(
            (schema, table, col.name, col.nullable, col.server_default)
        ),
    )
    migration.upgrade()
    assert columns == [
        ("core", "agent_memory_user_preferences", "memory_ciphertext", True, None)
    ]


def test_agent_memory_migration_extends_current_head() -> None:
    migration = _load_migration()
    assert migration.down_revision == "c6d4e8f2a913"


def test_agent_memory_migration_creates_governance_tables(monkeypatch: Any) -> None:
    migration = _load_migration()
    tables: list[str] = []
    monkeypatch.setattr(
        migration.op,
        "create_table",
        lambda name, *items, **kwargs: tables.append(name),
    )
    monkeypatch.setattr(migration.op, "create_index", lambda *args, **kwargs: None)

    migration.upgrade()

    assert tables == [
        "agent_memory_tenant_policies",
        "agent_memory_user_preferences",
        "agent_memory_clear_confirmations",
    ]
