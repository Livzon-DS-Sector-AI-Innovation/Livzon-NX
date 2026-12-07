"""能耗字段名修补迁移守护：表缺失环境跳过 + 链路正确。"""

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

REVISION = "f39aaf719c20"


def _script() -> ScriptDirectory:
    root = Path(__file__).resolve().parents[3]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    return ScriptDirectory.from_config(config)


def test_restore_energy_field_names_chain():
    """f39aaf719c20 接在 e81d0c32a741 之后，且并入 7a92d071c6e5 合并节点。"""
    script = _script()
    revision = script.get_revision(REVISION)
    assert revision is not None
    assert revision.down_revision == "e81d0c32a741"
    merge = script.get_revision("7a92d071c6e5")
    assert merge is not None
    assert set(merge.down_revision) == {"f39aaf719c20", "d4e7a1c9b3f6"}


def test_clean_rows_skips_missing_tables():
    """能耗表缺失的环境（如 dev 未部署能耗模块）必须跳过数据修补。"""
    script = _script()
    revision = script.get_revision(REVISION)
    assert revision is not None and revision.path is not None
    source = Path(revision.path).read_text(encoding="utf-8")
    assert "inspector.has_table(table_name, schema=\"energy\")" in source
    # 守卫必须在首次取连接之后、任何查询执行之前
    guard_pos = source.index("inspector.has_table")
    first_query = source.index("for row_id, data in connection.execute")
    assert guard_pos < first_query
    for table in ("meter_points", "workbook_edits", "import_batches"):
        assert f'clean_rows("{table}"' in source
