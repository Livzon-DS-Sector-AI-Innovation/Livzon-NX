"""排产按日期汇总：独立测试库上的端到端组装（存档 + 变动 + 异常 + 实际）。"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production import (
    fermentation_board_service,
    schedule_anomaly_service,
    schedule_daily_service,
    schedule_excel_service,
)
from app.modules.production.fermentation_batch_actual_models import (
    FermentationBatchActual,
)
from app.modules.production.schedule_anomaly_models import ScheduleAnomalyRecord
from app.modules.production.schedule_change_models import ScheduleChangeEvent
from app.modules.production.schedule_excel_models import ScheduleExcelArchive
from tests.unit.test_schedule_excel_service import _dr_schedule_rows

PRODUCT = "DR"
BATCH = "DR-26013"
FILE_PREFIX = "排产汇总测试-"
DATE_FROM, DATE_TO = date(2026, 4, 4), date(2026, 4, 20)


async def _cleanup(db_session: AsyncSession) -> None:
    mine = select(ScheduleExcelArchive.id).where(
        ScheduleExcelArchive.file_name.startswith(FILE_PREFIX)
    )
    await db_session.execute(
        delete(ScheduleChangeEvent).where(
            ScheduleChangeEvent.source_archive_id.in_(mine.scalar_subquery())
        )
    )
    await db_session.execute(
        delete(ScheduleExcelArchive).where(
            ScheduleExcelArchive.file_name.startswith(FILE_PREFIX)
        )
    )
    # 异常记录与实际产量里本产品的测试数据一并清掉
    await db_session.execute(
        delete(ScheduleAnomalyRecord).where(
            ScheduleAnomalyRecord.product_code == PRODUCT
        )
    )
    await db_session.execute(
        delete(FermentationBatchActual).where(
            FermentationBatchActual.product_code == PRODUCT,
            FermentationBatchActual.batch_no == BATCH,
        )
    )
    await db_session.commit()


@pytest.fixture
async def clean_data(db_session: AsyncSession):
    await _cleanup(db_session)
    yield
    await _cleanup(db_session)


async def _archive(
    db_session: AsyncSession, rows: list[list], name: str, *, fix: bool = False
) -> ScheduleExcelArchive:
    archive, _report = await schedule_excel_service.create_archive(
        db_session,
        product_code=PRODUCT,
        file_name=f"{FILE_PREFIX}{name}.xlsx",
        sheet_name="多拉排产",
        original_path=f"schedule_excel/{name}.xlsx",
        rows=rows,
        merges=[],
        col_widths=[],
        row_count=len(rows),
        col_count=5,
        history_fix=fix,
        history_fix_reason="测试：按新表修正历史",
    )
    return archive


async def _register(
    db_session: AsyncSession,
    *,
    anomaly_type: str,
    event_date: date,
    reason: str,
    batch_no: str | None = None,
    stage: str | None = None,
) -> None:
    await schedule_anomaly_service.create_anomaly(
        db_session,
        product_code=PRODUCT,
        batch_no=batch_no,
        stage=stage,
        anomaly_type=anomaly_type,
        event_date=event_date,
        reason=reason,
    )
    await db_session.commit()


async def _summary(db_session: AsyncSession) -> dict:
    # "今天"取汇总结束日的下一天：区间内的安排日都已过去
    return await schedule_daily_service.build_daily_summary(
        db_session,
        product_code=PRODUCT,
        date_from=DATE_FROM,
        date_to=DATE_TO,
        today=DATE_TO + timedelta(days=1),
    )


def _day(summary: dict, day: str) -> dict:
    return next(item for item in summary["days"] if item["date"] == day)


def _cancelled_dump_rows() -> list[list]:
    """第二版：进罐改到 B404，并取消 4/18 的放罐。"""
    changed = _dr_schedule_rows(["", "B404", "", "", ""])
    changed[7][3] = ""
    return changed


@pytest.mark.anyio
async def test_daily_summary_joins_plan_changes_and_anomalies(
    db_session: AsyncSession, clean_data: None
) -> None:
    await _archive(db_session, _dr_schedule_rows(["", "B403", "", "", ""]), "第一版")
    latest = await _archive(db_session, _cancelled_dump_rows(), "第二版", fix=True)

    # 还没登记原因：两天都是待补录
    summary = await _summary(db_session)
    assert summary["plan_uploaded_at"] == latest.created_at.isoformat()
    assert summary["summary"] == {
        "status_counts": {
            "pending": 2,
            "explained": 0,
            "registered": 0,
            "normal": 0,
            "blank": 15,
        },
        "pending_days": 2,
        "change_count": 2,
        "anomaly_count": 0,
    }
    fifth = _day(summary, "2026-04-05")
    assert fifth["status"] == "pending"
    assert fifth["events"] == [
        {
            "stage": "ferment",
            "stage_label": "发酵",
            "batch_no": BATCH,
            "tank_no": "B404",
            "planned_time": None,  # DR 排产表只有日期
            "change_kind": "moved",
            "change_label": "调整",
            "moved_from": None,
            # 安排日已过、没有实际记录：标成未录入
            "actual_inoculated_at": None,
            "actual_dumped_at": None,
            "actual_missing": True,
            "yield_kg": None,
        }
    ]
    assert [
        (c["change_kind"], c["change_label"], c["tank_no"], c["new_tank_no"])
        for c in fifth["changes"]
    ] == [("moved", "调整", "B403", "B404")]
    assert fifth["changes"][0]["recorded_at"] == latest.created_at.isoformat()
    eighteenth = _day(summary, "2026-04-18")
    # 已取消的放罐按变动记录补回当天
    assert [
        (e["stage"], e["batch_no"], e["change_kind"]) for e in eighteenth["events"]
    ] == [("dump", BATCH, "removed")]
    assert _day(summary, "2026-04-04")["status"] == "blank"

    # 登记批号异常：解释 4/5 换罐（登记在 4/6，7 天内）；4/18 的放罐取消还悬着
    await _register(
        db_session,
        batch_no="26013",
        stage="ferment",
        anomaly_type="delayed",
        event_date=date(2026, 4, 6),
        reason="3 号罐检修，改到 4 号罐",
    )
    summary = await _summary(db_session)
    assert _day(summary, "2026-04-05")["status"] == "explained"
    assert _day(summary, "2026-04-05")["changes"][0]["explained"] is True
    # 登记日当天没有安排也没有变动：状态为已登记
    sixth = _day(summary, "2026-04-06")
    assert sixth["status"] == "registered"
    assert sixth["anomalies"][0]["reason"] == "3 号罐检修，改到 4 号罐"
    assert _day(summary, "2026-04-18")["status"] == "pending"
    assert summary["summary"]["pending_days"] == 1
    assert summary["summary"]["anomaly_count"] == 1

    # 只按日期登记（不填批号）：解释当天全部变动
    await _register(
        db_session,
        anomaly_type="other",
        event_date=date(2026, 4, 18),
        reason="放罐计划取消",
    )
    summary = await _summary(db_session)
    assert _day(summary, "2026-04-18")["status"] == "explained"
    assert summary["summary"]["pending_days"] == 0

    # 登记作废后不再算已说明
    voided_id = UUID(_day(summary, "2026-04-18")["anomalies"][0]["id"])
    record = await schedule_anomaly_service.get_anomaly(db_session, voided_id)
    assert record is not None
    await schedule_anomaly_service.void_anomaly(
        db_session, record, void_reason="登记错了", updated_by=None
    )
    await db_session.commit()
    summary = await _summary(db_session)
    assert _day(summary, "2026-04-18")["status"] == "pending"


@pytest.mark.anyio
async def test_daily_summary_marks_restored_plan_and_actual_times(
    db_session: AsyncSession, clean_data: None
) -> None:
    await _archive(db_session, _dr_schedule_rows(["", "B403", "", "", ""]), "第一版")
    await _archive(db_session, _cancelled_dump_rows(), "第二版", fix=True)
    # 第三版把放罐加回来：4/18 先减后加，等于没变
    await _archive(
        db_session, _dr_schedule_rows(["", "B404", "", "", ""]), "第三版", fix=True
    )
    db_session.add(
        FermentationBatchActual(
            product_code=PRODUCT,
            batch_no=BATCH,
            inoculated_at=datetime(2026, 4, 5, 21, 30),
        )
    )
    await db_session.commit()

    summary = await _summary(db_session)

    eighteenth = _day(summary, "2026-04-18")
    assert [c["change_kind"] for c in eighteenth["changes"]] == ["removed", "added"]
    assert all(c["restored"] is True for c in eighteenth["changes"])
    # 当前安排里放罐还在：只显示一条（标记为本次新加），不再重复显示"已取消"
    assert [(e["stage"], e["change_kind"]) for e in eighteenth["events"]] == [
        ("dump", "added")
    ]
    assert eighteenth["status"] == "explained"
    fifth = _day(summary, "2026-04-05")
    assert fifth["events"][0]["actual_inoculated_at"] == "2026-04-05T21:30:00"
    assert fifth["events"][0]["actual_missing"] is False
    # 4/5 的换罐调整仍未登记原因
    assert fifth["status"] == "pending"


@pytest.mark.anyio
async def test_daily_summary_without_any_archive_is_all_blank(
    db_session: AsyncSession, clean_data: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """产品从没传过排产表：逐天都是无安排，不报错。"""

    async def _none(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(fermentation_board_service, "load_latest_archive", _none)

    summary = await _summary(db_session)

    assert {day["status"] for day in summary["days"]} == {"blank"}
    assert summary["plan_uploaded_at"] is None
    assert len(summary["days"]) == 17


@pytest.mark.anyio
@pytest.mark.parametrize("tank_history", [False, True])
async def test_unbounded_history_reads_periods_only_present_in_old_archives(
    db_session: AsyncSession,
    clean_data: None,
    tank_history: bool,
) -> None:
    april = _dr_schedule_rows(["", "B403", "", "", ""])
    may = _dr_schedule_rows(["", "B404", "", "", ""])
    may[0][0] = "102车间2026年05月份多拉计划（05.05）"
    for title, rows in [("四月", april), ("五月", may)]:
        db_session.add(
            ScheduleExcelArchive(
                product_code=PRODUCT,
                file_name=f"{FILE_PREFIX}{title}.xlsx",
                original_path=title,
                sheet_name=title,
                rows=rows,
            )
        )
        await db_session.commit()
    history = await schedule_daily_service.build_daily_summary(
        db_session,
        product_code=PRODUCT,
        date_from=None,
        date_to=None,
        tank_history=tank_history,
        today=date(2027, 1, 1),
    )
    assert _day(history, "2026-04-05")["events"][0]["tank_no"] == "B403"
    assert _day(history, "2026-05-05")["events"][0]["tank_no"] == "B404"


@pytest.mark.anyio
async def test_batch_output_follows_batch_across_range_and_counts_records(
    db_session: AsyncSession, clean_data: None
) -> None:
    await _archive(db_session, _dr_schedule_rows(["", "B403", "", "", ""]), "产量")
    await _archive(db_session, _cancelled_dump_rows(), "换罐", fix=True)
    for reason in ("换罐检修", "延后进罐"):
        await _register(
            db_session,
            anomaly_type="other",
            event_date=date(2026, 4, 6),
            reason=reason,
            batch_no=BATCH,
        )
    await fermentation_board_service.upsert_batch_actual(
        db_session,
        product_code=PRODUCT,
        batch_no=BATCH,
        dump_date=date(2026, 4, 19),
        yield_kg=0,
        provided_fields={"dump_date", "yield_kg"},
    )
    summary = await schedule_daily_service.build_daily_summary(
        db_session,
        product_code=PRODUCT,
        date_from=date(2026, 4, 5),
        date_to=date(2026, 4, 5),
        today=DATE_TO,
    )
    row = next(row for row in summary["batches"] if row["batch_no"] == BATCH)
    assert row["dumped_at"] == "2026-04-19"
    assert row["yield_kg"] == 0
    assert summary["days"][0]["changes"][0]["explained"]
    assert (await _summary(db_session))["summary"]["anomaly_count"] == 2

    saved = await fermentation_board_service.upsert_batch_actual(
        db_session,
        product_code=PRODUCT,
        batch_no=BATCH,
        yield_kg=125.5,
        provided_fields={"yield_kg"},
    )
    updated = await _summary(db_session)
    assert (
        next(r for r in updated["batches"] if r["batch_no"] == BATCH)["yield_kg"]
        == 125.5
    )
    assert _day(updated, "2026-04-19")["actuals"][0]["yield_kg"] == 125.5
    hidden = await schedule_daily_service.build_daily_summary(
        db_session,
        product_code=PRODUCT,
        date_from=DATE_FROM,
        date_to=DATE_TO,
        today=DATE_TO,
        include_actuals=False,
    )
    assert all(
        b["yield_kg"] is None and b["dumped_at"] is None for b in hidden["batches"]
    )
    assert not any(d["actuals"] for d in hidden["days"])

    # 不填日期时，换罐前后的罐号都能查到该批的完整产量和异常。
    for tank in ("B403", "B404"):
        history = await schedule_daily_service.build_daily_summary(
            db_session,
            product_code=PRODUCT,
            date_from=None,
            date_to=None,
            today=date(2027, 1, 1),
            tank_history=True,
        )
        schedule_daily_service.schedule_tracking.filter_tracking(
            history,
            [],
            tank_no=tank,
            batch_no="",
            only_pending=False,
            hide_blank=False,
        )
        tracked = next(r for r in history["batches"] if r["batch_no"] == BATCH)
        assert tracked["yield_kg"] == 125.5
        assert len(tracked["anomalies"]) == 2
        assert _day(history, "2026-04-19")["actuals"][0]["batch_no"] == BATCH

    await fermentation_board_service.delete_batch_actual(db_session, saved)
    deleted = await _summary(db_session)
    assert (
        next(r for r in deleted["batches"] if r["batch_no"] == BATCH)["yield_kg"]
        is None
    )
