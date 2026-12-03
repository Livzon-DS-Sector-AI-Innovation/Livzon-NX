"""妙搭作业票迁移断言（建表、列、索引、菜单改名、回退顺序）。"""

import importlib.util
from pathlib import Path
from unittest.mock import Mock

_VERSIONS = Path(__file__).resolve().parents[3] / "alembic/versions"
_NAME = "f3a91c7d84e2_add_miao_work_permit_mirror"


def _load():
    path = _VERSIONS / f"{_NAME}.py"
    spec = importlib.util.spec_from_file_location(_NAME, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_migration_revision_chain() -> None:
    module = _load()
    assert module.revision == "f3a91c7d84e2"
    assert module.down_revision == "b3d6f8a0c2e4"


def test_upgrade_creates_mirror_table_and_settings_columns(monkeypatch) -> None:
    module = _load()
    create_table, create_index = Mock(), Mock()
    add_column, execute = Mock(), Mock()
    monkeypatch.setattr(module.op, "create_table", create_table)
    monkeypatch.setattr(module.op, "create_index", create_index)
    monkeypatch.setattr(module.op, "add_column", add_column)
    monkeypatch.setattr(module.op, "execute", execute)

    module.upgrade()

    assert create_table.call_args.args[0] == "miao_work_permits"
    assert create_table.call_args.kwargs["schema"] == "safety"
    index_names = {call.args[0] for call in create_index.call_args_list}
    assert index_names == {
        "ix_miao_work_permits_no",
        "ix_miao_work_permits_type_status",
        "ix_miao_work_permits_created",
    }
    added = {call.args[1].name for call in add_column.call_args_list}
    assert added == {
        "miao_api_base_url",
        "miao_api_key",
        "miao_sync_enabled",
        "miao_last_sync_at",
        "miao_last_sync_status",
        "miao_last_sync_error",
    }
    # 菜单改名 UPDATE
    assert "作业票台账" in execute.call_args.args[0]


def test_downgrade_drops_table_and_columns(monkeypatch) -> None:
    module = _load()
    drop_table, drop_column = Mock(), Mock()
    execute = Mock()
    monkeypatch.setattr(module.op, "drop_table", drop_table)
    monkeypatch.setattr(module.op, "drop_column", drop_column)
    monkeypatch.setattr(module.op, "execute", execute)

    module.downgrade()

    assert drop_table.call_args.args[0] == "miao_work_permits"
    dropped = {call.args[1] for call in drop_column.call_args_list}
    assert "miao_api_key" in dropped and "miao_api_base_url" in dropped
    assert len(dropped) == 6
