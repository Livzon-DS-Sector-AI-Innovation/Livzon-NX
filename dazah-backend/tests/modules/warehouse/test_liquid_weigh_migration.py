"""液体过磅通知迁移链与模型列。"""

from pathlib import Path

from app.modules.warehouse.models import LiquidWeighNotifySettings, LiquidWeighTicket

MIGRATION = (
    Path(__file__).resolve().parents[3]
    / "alembic"
    / "versions"
    / "e1a7c4b9d2f0_liquid_weigh_inbound.py"
)


def test_liquid_weigh_migration_follows_current_head() -> None:
    text = MIGRATION.read_text(encoding="utf-8")
    assert 'revision: str = "e1a7c4b9d2f0"' in text
    assert 'down_revision: str | None = "d4a8c2b716ef"' in text
    assert "liquid_weigh_notify_settings" in text
    assert "liquid_weigh_tickets" in text


def test_liquid_weigh_models_use_warehouse_schema() -> None:
    assert LiquidWeighNotifySettings.__table__.schema == "warehouse"
    assert LiquidWeighTicket.__table__.schema == "warehouse"
    assert "encrypted_scale_password" in LiquidWeighNotifySettings.__table__.c
    assert "poll_interval_minutes" in LiquidWeighNotifySettings.__table__.c
    assert "weight_code" in LiquidWeighTicket.__table__.c
    assert "sent_targets" in LiquidWeighTicket.__table__.c
    assert "cards_updated" in LiquidWeighTicket.__table__.c
