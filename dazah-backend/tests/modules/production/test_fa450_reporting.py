from datetime import date

import pytest

from app.modules.production.fa450_feishu import Fa450SourceRow, Fa450WorkbookSnapshot
from app.modules.production.fa450_reporting import reconcile_fa450
from app.modules.production.fermentation_batch_actual_models import (
    FermentationBatchActual,
)
from app.modules.production.schedule_planned_events import DUMP, FERMENT, PlannedEvent


@pytest.mark.parametrize(
    ("batch", "expected", "issue"),
    [
        ("304A-1", ["304A"], None),
        ("302A-1", ["302A"], "罐号不一致"),
        ("FA26322", [], "飞书发酵罐号待核对"),
        ("304A-1/303A-1", [], "飞书发酵罐号待核对"),
    ],
)
def test_confirmed_tank_links_never_change_registered_yield(
    batch: str, expected: list[str], issue: str | None
) -> None:
    day = date(2026, 12, 9)
    number = "FA26322"
    registered = FermentationBatchActual(
        product_code="FA", batch_no=number, dump_date=day, yield_kg=0
    )
    row = Fa450SourceRow(
        section="summary",
        batch=batch,
        row=4,
        values={"O": batch, "AG": "303A", "BC": "0", "BE": "handoff1"},
        formulas={},
    )
    handoff = Fa450SourceRow(
        section="handoff",
        batch="HANDOFF1",
        row=4,
        values={"A": "2026/12/09"},
        formulas={},
    )
    snap = Fa450WorkbookSnapshot(rows=[row, handoff], links={number: batch})
    events = [PlannedEvent(stage, number, "304A", day) for stage in [FERMENT, DUMP]]
    details = reconcile_fa450({number: registered}, events, snap)
    assert details[number]["actual_tanks"] == expected
    assert details[number]["review_reason"] == issue
    assert details[number]["source_date"] == "2026-12-09"
    assert details[number]["source_kg"] == 0
    assert registered.yield_kg == 0
    row.values["BC"] = "1"
    assert (
        "产量不一致"
        in reconcile_fa450({number: registered}, events, snap)[number]["review_reason"]
    )
    snap.rows.append(row)
    duplicate = reconcile_fa450({number: registered}, events, snap)[number]
    assert duplicate["actual_tanks"] == []
    assert "重复" in duplicate["review_reason"]
    snap.links.clear()
    if batch != number:
        assert reconcile_fa450({number: registered}, events, snap) == {}
