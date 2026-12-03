"""多签署人迁移结构守护：单 head、链路正确、与模型表结构对齐。"""

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory


def _script() -> ScriptDirectory:
    root = Path(__file__).resolve().parents[3]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    return ScriptDirectory.from_config(config)


def test_commitment_multi_signers_migration_chains_single_head():
    """c8e1f3a7d9b4 接在 5782405bdc8b 之后，且迁移链保持单 head。"""
    script = _script()
    heads = script.get_heads()
    assert len(heads) == 1, f"迁移必须保持单 head，当前: {heads}"
    revision = script.get_revision("c8e1f3a7d9b4")
    assert revision is not None
    assert revision.down_revision == "5782405bdc8b"


def test_commitment_multi_signers_migration_changes():
    """迁移内容：签名表唯一索引换 (date, signer) + signer 非空 + 设置加列。"""
    script = _script()
    revision = script.get_revision("c8e1f3a7d9b4")
    assert revision is not None and revision.path is not None
    source = Path(revision.path).read_text(encoding="utf-8")
    assert "uq_safety_commitment_signatures_date_signer" in source
    assert '"signer_open_id"' in source
    assert "commitment_signers" in source
    # 旧的单列唯一索引必须先 drop 再建新索引
    drop_pos = source.index(
        '"uq_safety_commitment_signatures_date"', source.index("def upgrade")
    )
    create_pos = source.index(
        '"uq_safety_commitment_signatures_date_signer"',
        source.index("def upgrade"),
    )
    assert drop_pos < create_pos


def test_commitment_signature_model_matches_migration():
    """模型与迁移对齐：唯一索引含 (report_date, signer_open_id)。"""
    from app.modules.safety.models import SafetyCommitmentSignature

    index_columns = {
        index.name: [col.name for col in index.columns]
        for index in SafetyCommitmentSignature.__table_args__
        if hasattr(index, "columns")
    }
    signer_index = index_columns.get(
        "uq_safety_commitment_signatures_date_signer"
    )
    assert signer_index is not None
    assert signer_index == ["report_date", "signer_open_id"]
    assert SafetyCommitmentSignature.__table__.c.signer_open_id.nullable is False


def test_commitment_signers_setting_column_exists():
    """设置模型含 commitment_signers 列表列（JSON）。"""
    from sqlalchemy import JSON  # noqa: F401 — 属性存在性断言

    from app.modules.safety.models import SafetyFeishuAppSettings

    column = SafetyFeishuAppSettings.__table__.c.commitment_signers
    assert column is not None
    assert column.nullable is True
