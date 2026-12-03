"""安全部确认与汇总推送设置迁移守护：单 head、链路正确、与模型表结构对齐。"""

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

REVISION = "b3d6f8a0c2e4"


def _script() -> ScriptDirectory:
    root = Path(__file__).resolve().parents[3]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    return ScriptDirectory.from_config(config)


def test_commitment_safety_confirm_migration_chains_single_head():
    """b3d6f8a0c2e4 接在 c8e1f3a7d9b4 之后，且迁移链保持单 head。"""
    script = _script()
    heads = script.get_heads()
    assert len(heads) == 1, f"迁移必须保持单 head，当前: {heads}"
    revision = script.get_revision(REVISION)
    assert revision is not None
    assert revision.down_revision == "c8e1f3a7d9b4"


def test_commitment_safety_confirm_migration_changes():
    """迁移内容：日报加安全部确认三列，设置加安全部人员与汇总推送时间。"""
    script = _script()
    revision = script.get_revision(REVISION)
    assert revision is not None and revision.path is not None
    source = Path(revision.path).read_text(encoding="utf-8")

    for column in (
        "safety_confirmed_at",
        "safety_confirmed_by",
        "safety_confirm_source",
        "commitment_safety_user_ids",
        "commitment_summary_push_time",
    ):
        assert f'"{column}"' in source

    # upgrade 全为 ADD COLUMN，downgrade 对应 DROP COLUMN
    upgrade_source = source[source.index("def upgrade") : source.index("def downgrade")]
    downgrade_source = source[source.index("def downgrade") :]
    assert upgrade_source.count("op.add_column") == 5
    assert "op.drop_column" not in upgrade_source
    assert downgrade_source.count("op.drop_column") == 5
    assert "op.add_column" not in downgrade_source


def test_commitment_report_model_matches_migration():
    """日报模型含安全部确认三列，且来源列为 feishu|web 口径备注。"""
    from app.modules.safety.models import SafetyCommitmentReport

    table = SafetyCommitmentReport.__table__
    for column in (
        "safety_confirmed_at",
        "safety_confirmed_by",
        "safety_confirm_source",
    ):
        assert table.c[column].nullable is True
    assert table.c.safety_confirmed_at.type.timezone is True


def test_commitment_settings_model_matches_migration():
    """设置模型含安全部人员列表与汇总推送时间（默认 14:00）。"""
    from app.modules.safety.models import SafetyFeishuAppSettings

    table = SafetyFeishuAppSettings.__table__
    assert table.c.commitment_safety_user_ids.nullable is True
    column = table.c.commitment_summary_push_time
    assert column.nullable is True
    assert column.server_default is not None
    assert "14:00" in str(column.server_default.arg)
