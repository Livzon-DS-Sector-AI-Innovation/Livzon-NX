"""采购合同台账迁移会在 procurement schema 建配置表和同步行表。"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

MIGRATION_PATH = (
    Path(__file__).parents[2]
    / "alembic"
    / "versions"
    / "e7b3c9a1d4f2_add_procurement_contract_ledger.py"
)


def _load_migration() -> Any:
    spec = importlib.util.spec_from_file_location(
        "procurement_contract_ledger_migration",
        MIGRATION_PATH,
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_contract_ledger_migration_creates_config_and_rows(
    monkeypatch: Any,
) -> None:
    migration = _load_migration()
    created: list[tuple[str, dict[str, object]]] = []

    def capture_create_table(table_name: Any, *_columns: Any, **kwargs: Any) -> Any:
        created.append((str(table_name), kwargs))

    monkeypatch.setattr(migration.op, "create_table", capture_create_table)
    monkeypatch.setattr(migration.op, "create_index", lambda *_args, **_kwargs: None)
    migration.upgrade()

    assert migration.revision == "e7b3c9a1d4f2"
    assert migration.down_revision == "d4a8c2e6b1f0"
    assert [name for name, _kwargs in created] == [
        "contract_ledger_configs",
        "contract_ledger_rows",
    ]
    assert all(kwargs.get("schema") == "procurement" for _name, kwargs in created)


def test_contract_ledger_merge_joins_the_current_main_head() -> None:
    merge_path = (
        Path(__file__).parents[2]
        / "alembic"
        / "versions"
        / "a9c4e1b7d2f6_merge_contract_ledger_with_main.py"
    )
    spec = importlib.util.spec_from_file_location(
        "procurement_contract_ledger_merge",
        merge_path,
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.revision == "a9c4e1b7d2f6"
    assert module.down_revision == ("6dc2a743b815", "e7b3c9a1d4f2")
