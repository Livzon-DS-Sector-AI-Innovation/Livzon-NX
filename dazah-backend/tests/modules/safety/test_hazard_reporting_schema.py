import runpy
from pathlib import Path
from unittest.mock import Mock

from alembic import op
from app.modules.safety.models import (
    HazardCase,
    HazardDispatch,
    HazardEvidence,
    HazardFlowVersion,
)


def test_hazard_migration_matches_models(monkeypatch):
    path = (
        Path(__file__).resolve().parents[3]
        / "alembic/versions/d4a8c2b716ef_safety_hazard_reporting.py"
    )
    migration = runpy.run_path(str(path))
    assert migration["down_revision"] == "c9e4a7b2d1f0"
    operations = Mock()
    for method in ("create_table", "create_index", "drop_table"):
        monkeypatch.setattr(op, method, getattr(operations, method))
    migration["upgrade"]()
    models = [HazardFlowVersion, HazardCase, HazardDispatch, HazardEvidence]
    assert operations.create_table.call_count == len(models)
    for call, model in zip(operations.create_table.call_args_list, models, strict=True):
        assert call.kwargs["schema"] == "safety"
        assert call.args[0] == model.__tablename__
        expected = model.__table__.columns
        assert {c.name: c.nullable for c in call.args[1:]} == {
            c.name: c.nullable for c in expected
        }
    migration["downgrade"]()
    assert [c.args[0] for c in operations.drop_table.call_args_list] == [
        m.__tablename__ for m in reversed(models)
    ]
