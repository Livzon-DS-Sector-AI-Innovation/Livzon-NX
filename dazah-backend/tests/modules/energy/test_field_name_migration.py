import importlib.util
from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest

from alembic import op
from app.modules.energy.ledger_models import (
    EnergyImportBatch,
    EnergyMeterPoint,
    EnergyWorkbookEdit,
)


@pytest.mark.asyncio
async def test_energy_field_name_migration_keeps_columns_values_and_identity(
    db_session, monkeypatch
):
    path = (
        Path(__file__).parents[3]
        / "alembic"
        / "versions"
        / "f39aaf719c20_restore_energy_field_names.py"
    )
    spec = importlib.util.spec_from_file_location("energy_name_cleanup", path)
    assert spec and spec.loader
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    contaminated = "开发验证 · 103-2车间（月末抄表）〔C列〕（原表数值单位）"
    name = "103-2车间（月末抄表）"
    point = EnergyMeterPoint(
        code=uuid4().hex, definition={"name": contaminated, "source_column": 3}
    )
    report = EnergyWorkbookEdit(
        period=date(2089, 3, 1),
        dataset="电量",
        version=5,
        definition={
            "fields": {"3": {"label": contaminated, "feishu_input": True}},
            "cells": {"C2": {"kind": "number", "content": "7"}},
        },
    )
    source = EnergyImportBatch(
        content_hash=uuid4().hex,
        payload={
            "sheets": [
                {
                    "headers": ["日期", "车间开发验证备注", contaminated],
                    "source_grid": [[contaminated]],
                }
            ]
        },
    )
    db_session.add_all([point, report, source])
    await db_session.flush()
    original_id = point.id

    def execute(session, operation):
        monkeypatch.setattr(op, "get_bind", session.connection)
        operation()

    await db_session.run_sync(execute, migration.upgrade)
    await db_session.refresh(point)
    await db_session.refresh(report)
    await db_session.refresh(source)
    assert point.id == original_id
    assert point.definition == {
        "name": name,
        "source_column": 3,
        "source_label_repeated": True,
    }
    assert report.definition == {
        "fields": {"3": {"label": name, "feishu_input": True}},
        "cells": {"C2": {"kind": "number", "content": "7"}},
    }
    assert source.payload["sheets"] == [
        {
            "headers": ["日期", "车间开发验证备注", name],
            "source_grid": [[contaminated]],
        },
    ]

    await db_session.run_sync(execute, migration.downgrade)
    await db_session.refresh(point)
    assert point.definition == {"name": f"{name}〔C列〕", "source_column": 3}
