from datetime import date
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production import schedule_daily_service
from app.modules.production.daily_report_export import sections
from app.modules.production.daily_report_service import (
    DailyContent,
    DailyReport,
    summarize,
)
from app.modules.production.fa450_feishu import Fa450SourceRow
from app.modules.production.fermentation_batch_actual_models import (
    FermentationBatchActual,
)
from app.modules.production.lv_reporting import reconcile_lv
from app.modules.production.schedule_excel_models import ScheduleExcelArchive
from app.modules.production.schedule_planned_events import FERMENT, PlannedEvent
from app.modules.production.schedule_tracking import build_tracking, filter_tracking
from tests.unit.test_fermentation_board_service import _statin_rows

BATCH = "LV-26053"
DAY = date(2026, 9, 20)
PLAN = [PlannedEvent(FERMENT, BATCH, "301B", DAY)]


def source(kg: str = "133,000", tank: str = "301B") -> Fa450SourceRow:
    return Fa450SourceRow(
        section="summary",
        batch=BATCH,
        row=5,
        formulas={},
        values={"V": tank, "AR": "2026/9/20", "BB": kg, "W": "2026-09-01"},
    )


async def test_mixed_schedule_history_rolls_up_only_authorized_product(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_session.add(
        ScheduleExcelArchive(
            product_code="MV",
            rows=_statin_rows(),
            file_name="mixed.xlsx",
            sheet_name="plan",
            original_path="mixed.xlsx",
        )
    )
    await db_session.flush()
    measured = source(tank="305B")
    measured.batch = "LV-26016"
    measured.values.update(W="2026-06-11", AR="2026-06-20")
    reader = AsyncMock(return_value=SimpleNamespace(rows=[measured]))
    monkeypatch.setattr(schedule_daily_service, "read_snapshot", reader)

    async def read(code: str, allowed: bool = True) -> dict[str, Any]:
        return await schedule_daily_service.build_daily_summary(
            db_session,
            product_code=code,
            date_from=date(2026, 6, 1),
            date_to=date(2026, 6, 30),
            today=DAY,
            include_actuals=allowed,
            tank_history=True,
        )

    mv = await read("MV")
    assert mv["batches"] and all(
        row["batch_no"].startswith("MV-") for row in mv["batches"]
    )
    hidden = await read("LV", False)
    assert all(
        not row["data_status"] and row["yield_kg"] is None for row in hidden["batches"]
    )
    reader.assert_not_awaited()
    lv = await read("LV")
    assert all(row["batch_no"].startswith("LV-") for row in lv["batches"])
    row = next(b for b in lv["batches"] if b["batch_no"] == "LV-26016")
    assert row["yield_kg"] == 133000 and row["yield_source"] == "飞书"
    assert row["inoculated_at"] == "2026-06-11" and row["dumped_at"] == "2026-06-20"
    assert summarize("LV", date(2026, 6, 20), lv).output == 133000
    assert not db_session.dirty and not db_session.new


def test_read_only_kg_and_conflict() -> None:
    actuals, info = reconcile_lv({}, PLAN, [source()])
    assert actuals[BATCH].dump_date == DAY
    assert actuals[BATCH].yield_kg == 133000
    assert info[BATCH]["actual_tanks"] == ["301B"]
    original = FermentationBatchActual(batch_no=BATCH, yield_kg=0)
    actuals, info = reconcile_lv({BATCH: original}, PLAN, [source()])
    assert actuals[BATCH].yield_kg == 0 and original.dump_date is None
    assert "产量不一致" in info[BATCH]["review_reason"]


def test_duplicate_mismatched_invalid_and_zero() -> None:
    for rows in ([source(), source()], [source(tank="302B")], [source("1,00")]):
        actuals, info = reconcile_lv({}, PLAN, rows)
        assert actuals[BATCH].yield_kg is None
        assert info[BATCH]["review_reason"]
    assert reconcile_lv({}, PLAN, [source("0")])[0][BATCH].yield_kg == 0


def test_tank_history_and_pending_status() -> None:
    key = DAY.isoformat()
    for plan, tank, status in [
        (PLAN, "301B", "已关联"),
        (PLAN, "301A", "待核对"),
        ([], "301B", "仅有实绩"),
    ]:
        actuals, info = reconcile_lv({}, plan, [source(tank=tank)])
        day: dict[str, Any] = dict(
            date=key, status="blank", anomalies=[], changes=[], events=[]
        )
        batches = build_tracking(
            [day], plan, actuals, date_from=DAY, date_to=DAY, details=info
        )
        summary = dict(days=[day], batches=batches, date_from=key, date_to=key)
        filter_tracking(
            summary,
            [],
            batch_no="",
            ferment_tank_no=tank,
            data_status=status,
            only_pending=False,
            hide_blank=False,
        )
        assert summary["batches"][0]["data_status"] == status
        assert batches[0]["inoculated_at"] == ("2026-09-01" if tank == "301B" else None)
        if tank == "301A":
            assert summarize("LV", DAY, summary).output is None
            assert summarize("LV", DAY, summary).pending
        else:
            assert summarize("LV", DAY, summary).output == 133000


def test_export_never_lists_other_days_output_as_today() -> None:
    day: dict[str, Any] = dict(
        date=DAY.isoformat(), status="blank", anomalies=[], changes=[], events=[]
    )
    actuals = {
        BATCH: FermentationBatchActual(
            batch_no=BATCH, dump_date=date(2026, 9, 21), yield_kg=100
        )
    }
    batches = build_tracking([day], PLAN, actuals, date_from=DAY, date_to=DAY)
    batches[0]["inoculated_at"] = DAY.isoformat()
    report = DailyReport(
        content=DailyContent(
            day=DAY, items=[summarize("LV", DAY, dict(days=[day], batches=batches))]
        ),
        digest="x",
        versions=[],
    )
    assert sections(report)["批次明细"][1][5] is None


def test_report_counts_both_members_but_one_weight() -> None:
    key = DAY.isoformat()
    day: dict[str, Any] = dict(
        date=key, status="blank", anomalies=[], changes=[], events=[]
    )
    actuals = {
        name: FermentationBatchActual(batch_no=name, dump_date=DAY, yield_kg=kg)
        for name, kg in (("LV-26052/053", 120), ("LV-26052", 50), ("LV-26053", 70))
    }
    batches = build_tracking([day], [], actuals, date_from=DAY, date_to=DAY)
    item = summarize("LV", DAY, dict(days=[day], batches=batches))
    assert item.actual == 2 and item.output == 120 and item.month_output == 120
