"""非槽车入库单迁移链与模型列。"""

from pathlib import Path

from app.modules.warehouse.models import SolidInboundTicket

MIGRATION = (
    Path(__file__).resolve().parents[3]
    / "alembic"
    / "versions"
    / "c3e8a1b7d4f2_solid_inbound_tickets.py"
)


def test_solid_inbound_migration_follows_liquid_head() -> None:
    text = MIGRATION.read_text(encoding="utf-8")
    assert 'revision: str = "c3e8a1b7d4f2"' in text
    assert 'down_revision: str | None = "b7d4e2a9c1f0"' in text
    assert "solid_inbound_tickets" in text


def test_solid_inbound_model_uses_warehouse_schema() -> None:
    assert SolidInboundTicket.__table__.schema == "warehouse"
    assert "weight_code" in SolidInboundTicket.__table__.c
    assert "厂内批号" not in SolidInboundTicket.__table__.c
