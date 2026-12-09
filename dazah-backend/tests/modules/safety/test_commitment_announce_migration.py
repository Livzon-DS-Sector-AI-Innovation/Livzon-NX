"""承诺公告生效推送接收人迁移守护：单 head、链路正确、加列内容对齐。"""

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

REVISION = "b3e9f1a5c7d2"


def _script() -> ScriptDirectory:
    root = Path(__file__).resolve().parents[3]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    return ScriptDirectory.from_config(config)


def test_commitment_announce_migration_chains_single_head():
    """b3e9f1a5c7d2 接在合并点 f2c7a9e4b1d8 之后，且迁移链保持单 head。"""
    script = _script()
    heads = script.get_heads()
    assert len(heads) == 1, f"迁移必须保持单 head，当前: {heads}"
    revision = script.get_revision(REVISION)
    assert revision is not None
    assert revision.down_revision == "f2c7a9e4b1d8"


def test_commitment_announce_migration_changes():
    """迁移内容：设置表加 commitment_announce_user_ids 一列。"""
    script = _script()
    revision = script.get_revision(REVISION)
    assert revision is not None and revision.path is not None
    source = Path(revision.path).read_text(encoding="utf-8")

    assert '"commitment_announce_user_ids"' in source
    assert '"feishu_app_settings"' in source

    upgrade_source = source[
        source.index("def upgrade") : source.index("def downgrade")
    ]
    downgrade_source = source[source.index("def downgrade") :]
    assert upgrade_source.count("op.add_column") == 1
    assert "op.drop_column" not in upgrade_source
    assert downgrade_source.count("op.drop_column") == 1
    assert "op.add_column" not in downgrade_source


def test_announce_user_ids_in_settings_schema_and_model():
    """模型与设置 schema 都有该字段（读写链路对齐）。"""
    from app.modules.safety.models import SafetyFeishuAppSettings
    from app.modules.safety.schemas.feishu_settings import (
        SafetyFeishuAppSettingsDetail,
        UpdateSafetyFeishuAppSettingsRequest,
    )

    assert hasattr(SafetyFeishuAppSettings, "commitment_announce_user_ids")
    assert (
        "commitment_announce_user_ids"
        in SafetyFeishuAppSettingsDetail.model_fields
    )
    assert (
        "commitment_announce_user_ids"
        in UpdateSafetyFeishuAppSettingsRequest.model_fields
    )
