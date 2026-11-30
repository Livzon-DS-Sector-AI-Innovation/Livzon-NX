"""Verify that the energy migration disables only the retired menu records."""

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql.dml import Update

MIGRATION_PATH = (
    Path(__file__).resolve().parents[3]
    / "alembic"
    / "versions"
    / "4c8e2b9d6a51_retire_energy_analysis_menus.py"
)


def test_disables_active_menu_rows_for_the_two_retired_pages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = importlib.util.spec_from_file_location(
        "energy_menu_retirement", MIGRATION_PATH
    )
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    statements: list[Update] = []
    monkeypatch.setattr(migration.op, "execute", statements.append)
    migration.upgrade()

    actual_menus = set()
    assert len(statements) == 2
    for statement in statements:
        compiled = statement.compile(dialect=postgresql.dialect())
        sql = str(compiled)
        params = compiled.params
        actual_menus.add((params["key_1"], params["route_path_1"]))
        assert sql.startswith("UPDATE identity.menus SET status=")
        assert "identity.menus.is_deleted IS false" in sql
        assert params["status_1"] == "active"
        assert params["status"] == "disabled"

    assert actual_menus == {
        ("energy:analysis", "/energy/analysis"),
        ("energy:data-quality", "/energy/data-quality"),
    }
