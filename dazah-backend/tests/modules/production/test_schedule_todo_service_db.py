"""排产待处理事项：独立测试库上的端到端验证（存档 + 变动 + 异常 + 实际 + 标记）。"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production import (
    schedule_anomaly_service,
    schedule_daily_service,
    schedule_excel_service,
)
from app.modules.production import (
    schedule_todo_service as todo,
)
from app.modules.production.fermentation_batch_actual_models import (
    FermentationBatchActual,
)
from app.modules.production.schedule_anomaly_models import ScheduleAnomalyRecord
from app.modules.production.schedule_change_models import ScheduleChangeEvent
from app.modules.production.schedule_excel_models import ScheduleExcelArchive
from app.modules.production.schedule_note_models import ScheduleNoteDismissal

PRODUCT = "FA"
# "今天"由调用方给出：区间内的安排日都已经过去
TODAY = date(2027, 4, 1)
TITLE = "2027年03月27日～2027年04月26日103车间FA450T罐排产"
FILE_PREFIX = "排产待处理测试-"
REASON_PREFIX = "待处理测试："
NOTE = "303A异常，28号减一批查罐"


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
    await db_session.execute(
        delete(ScheduleAnomalyRecord).where(
            ScheduleAnomalyRecord.product_code == PRODUCT,
            ScheduleAnomalyRecord.reason.startswith(REASON_PREFIX),
        )
    )
    await db_session.execute(
        delete(ScheduleNoteDismissal).where(
            ScheduleNoteDismissal.product_code == PRODUCT
        )
    )
    await db_session.execute(
        delete(FermentationBatchActual).where(
            FermentationBatchActual.product_code == PRODUCT,
            FermentationBatchActual.batch_no.like("FA-M%")
            | FermentationBatchActual.batch_no.like("FA-R%"),
        )
    )
    await db_session.commit()


@pytest.fixture
async def clean_data(db_session: AsyncSession):
    await _cleanup(db_session)
    yield
    await _cleanup(db_session)


def _rows(ferment: list[str], notes: list[str] | None = None) -> list[list]:
    """一个 FA 周期块（27～30 日四列）：发酵罐批号与备注可定制。

    备注按真实表的写法：标签只写在第一行，后面每条备注各占一行。
    """
    rows: list[list] = [
        [TITLE, "", "", "", ""],
        ["", "日期", 27, 28, 29, 30],
        ["时间", "罐号", "", "", "", ""],
        ["种子罐", "", "FA-S0", "FA-S1", "FA-S2", "FA-S3"],
        ["罐号", "", "202A", "201A", "202A", "201A"],
        ["接种时间", "", "20:00", "20:00", "20:00", "20:00"],
        ["发酵罐", "", *ferment],
        ["罐号", "", "302A", "303A", "304A", "302A"],
        ["移种时间", "", "21:00", "21:00", "21:00", "21:00"],
    ]
    for number, note in enumerate(notes or []):
        rows.append(["备注", note] if number == 0 else ["", note])
    rows.append(["", "", "", "", "", ""])
    return rows


async def _archive(db_session: AsyncSession, rows: list[list], name: str) -> None:
    await schedule_excel_service.create_archive(
        db_session,
        product_code=PRODUCT,
        file_name=f"{FILE_PREFIX}{name}.xlsx",
        sheet_name="FA排产",
        original_path=f"schedule_excel/{name}.xlsx",
        rows=rows,
        merges=[],
        col_widths=[],
        row_count=len(rows),
        col_count=6,
    )


async def _register(
    db_session: AsyncSession,
    *,
    event_date: date,
    batch_no: str | None = None,
    note_key: str | None = None,
) -> ScheduleAnomalyRecord:
    record = await schedule_anomaly_service.create_anomaly(
        db_session,
        product_code=PRODUCT,
        batch_no=batch_no,
        stage="ferment" if batch_no else None,
        anomaly_type="reduced",
        event_date=event_date,
        reason=f"{REASON_PREFIX}罐体检查",
        note_key=note_key,
    )
    await db_session.commit()
    return record


async def _actual(db_session: AsyncSession, batch_no: str, at: datetime) -> None:
    db_session.add(
        FermentationBatchActual(
            product_code=PRODUCT, batch_no=batch_no, inoculated_at=at
        )
    )
    await db_session.commit()


async def _drafts(db_session: AsyncSession) -> list[dict]:
    return await todo.list_note_drafts(db_session, product_code=PRODUCT)


async def _open_changes(db_session: AsyncSession, today: date = TODAY) -> list[dict]:
    return await todo.list_open_changes(db_session, product_code=PRODUCT, today=today)


async def test_note_drafts_show_once_and_clear_after_register_or_dismiss(
    db_session: AsyncSession, clean_data: None
) -> None:
    await _archive(
        db_session,
        _rows(
            ["FA-M0", "FA-M1", "FA-M2", "FA-M3"],
            ["1.本周期共放罐4批", f"2.{NOTE}"],
        ),
        "v1",
    )

    drafts = await _drafts(db_session)

    # 「共放罐4批」不是减批备注；减批备注读出日期、罐号，序号已去掉
    assert [
        (d["status"], d["event_date"], d["tank_no"], d["text"]) for d in drafts
    ] == [("pending", "2027-03-28", "303A", NOTE)]
    key = drafts[0]["note_key"]

    # 忽略后不再提示；恢复又回到待确认
    await todo.dismiss_note(
        db_session, product_code=PRODUCT, key=key, text=NOTE, user_id=None
    )
    await db_session.commit()
    assert [d["status"] for d in await _drafts(db_session)] == ["dismissed"]
    await todo.restore_note(db_session, product_code=PRODUCT, key=key)
    await db_session.commit()
    assert [d["status"] for d in await _drafts(db_session)] == ["pending"]

    # 带着备注标识登记异常：这条备注算已确认，不再出现
    await _register(db_session, event_date=date(2027, 3, 28), note_key=key)
    assert await _drafts(db_session) == []

    # 登记后来又作废：草稿重新出现
    rows = await schedule_anomaly_service.list_anomalies_for_export(
        db_session, product_code=PRODUCT, include_voided=True
    )
    target = next(row.record for row in rows if row.record.note_key == key)
    await schedule_anomaly_service.void_anomaly(
        db_session, target, void_reason="测试作废", updated_by=None
    )
    await db_session.commit()
    assert [d["status"] for d in await _drafts(db_session)] == ["pending"]


async def test_note_dismiss_is_per_product_and_validated(
    db_session: AsyncSession, clean_data: None
) -> None:
    await _archive(db_session, _rows(["FA-M0", "", "", ""], [NOTE]), "v1")
    key = (await _drafts(db_session))[0]["note_key"]

    with pytest.raises(todo.TodoValidationError):
        await todo.dismiss_note(
            db_session, product_code=PRODUCT, key="  ", text=NOTE, user_id=None
        )
    with pytest.raises(todo.TodoValidationError):
        await todo.dismiss_note(
            db_session, product_code=PRODUCT, key=key, text=" ", user_id=None
        )
    with pytest.raises(todo.TodoNotFoundError):
        await todo.restore_note(db_session, product_code=PRODUCT, key=key)
    # 别的产品忽略过同一句话，不影响本产品
    await todo.dismiss_note(
        db_session, product_code="DR", key=key, text=NOTE, user_id=None
    )
    await db_session.commit()
    assert [d["status"] for d in await _drafts(db_session)] == ["pending"]


async def test_open_changes_clear_once_explained_or_dismissed(
    db_session: AsyncSession, clean_data: None
) -> None:
    await _archive(db_session, _rows(["FA-M0", "FA-M1", "FA-M2", "FA-M3"]), "v1")
    await _archive(db_session, _rows(["", "FA-M1", "FA-M2", "FA-M3"]), "v2")

    changes = await _open_changes(db_session)
    # 换表后少了 FA-M0：列为待处理；没人换的表算自动同步
    assert [(c["change_kind"], c["event_date"], c["batch_no"]) for c in changes] == [
        ("removed", "2027-03-27", "FA-M0")
    ]
    change = changes[0]
    assert change["source_label"] == "自动同步"
    assert change["recorded_at"] is not None
    assert change["repeat"] == 1
    when = change["recorded_at"][5:16].replace("T", " ")
    assert todo.change_alert_text(changes) == (
        f"【换表】03-27 共 1 处排产变动待补录原因（自动同步 {when} 换的表）"
    )

    # 登记了原因：不再提示
    await _register(db_session, event_date=date(2027, 3, 27), batch_no="FA-M0")
    assert await _open_changes(db_session) == []

    # 又少了 FA-M1：没标记过的不能"撤销"；标记不用处理后不再提示，撤销后又回来
    await _archive(db_session, _rows(["", "", "FA-M2", "FA-M3"]), "v3")
    (change,) = await _open_changes(db_session)
    assert change["batch_no"] == "FA-M1"
    change_id = UUID(change["id"])
    with pytest.raises(todo.TodoValidationError):
        await todo.restore_change(db_session, product_code=PRODUCT, change_id=change_id)
    await todo.dismiss_change(
        db_session, product_code=PRODUCT, change_id=change_id, user_id=None
    )
    await db_session.commit()
    assert await _open_changes(db_session) == []
    await todo.restore_change(db_session, product_code=PRODUCT, change_id=change_id)
    await db_session.commit()
    assert [c["batch_no"] for c in await _open_changes(db_session)] == ["FA-M1"]

    # 只对这一次的变动不提示：这一批加回来（等于没变，不提示）之后再减，仍然提示
    await todo.dismiss_change(
        db_session, product_code=PRODUCT, change_id=change_id, user_id=None
    )
    await db_session.commit()
    await _archive(db_session, _rows(["", "FA-M1", "FA-M2", "FA-M3"]), "v4")
    assert await _open_changes(db_session) == []
    await _archive(db_session, _rows(["", "", "FA-M2", "FA-M3"]), "v5")
    kinds = [
        (c["change_kind"], c["event_date"], c["batch_no"])
        for c in await _open_changes(db_session)
    ]
    assert kinds == [("removed", "2027-03-28", "FA-M1")]


async def test_repeated_changes_of_one_batch_are_listed_once_and_dismissed_together(
    db_session: AsyncSession, clean_data: None
) -> None:
    await _archive(db_session, _rows(["FA-M0", "", "", ""]), "v1")
    retanked = _rows(["FA-M0", "", "", ""])
    retanked[7][2] = "305A"  # FA-M0 改到 305A 罐
    await _archive(db_session, retanked, "v2")
    delayed = _rows(["FA-M0", "", "", ""])
    delayed[8][2] = "22:00"  # 移种时间从 21:00 挪到 22:00
    await _archive(db_session, delayed, "v3")

    # 同一天同一批的两处变动只列最新的一处，注明共几处
    changes = await _open_changes(db_session)
    assert [(c["change_kind"], c["batch_no"], c["repeat"]) for c in changes] == [
        ("moved", "FA-M0", 2)
    ]

    # 标记不用处理：这一批这一天已有的变动一并标记
    await todo.dismiss_change(
        db_session, product_code=PRODUCT, change_id=UUID(changes[0]["id"]), user_id=None
    )
    await db_session.commit()
    assert await _open_changes(db_session) == []
    marked = (
        await db_session.scalars(
            select(ScheduleChangeEvent).where(
                ScheduleChangeEvent.product_code == PRODUCT
            )
        )
    ).all()
    assert len(marked) == 2
    assert all(event.dismissed_at is not None for event in marked)


async def test_missing_inoculation_reminder_needs_a_recorded_actual_source(
    db_session: AsyncSession, clean_data: None
) -> None:
    await _archive(db_session, _rows(["FA-M0", "FA-M1", "FA-M2", "FA-M3"]), "v1")

    async def missing() -> list[dict]:
        return await todo.list_missing_inoculations(
            db_session, product_code=PRODUCT, today=TODAY
        )

    # 这个产品没人录过实际进罐：不提醒，免得天天误报
    assert await missing() == []

    for index in range(3):
        await _actual(db_session, f"FA-R{index}", datetime(2027, 3, 20 + index, 8, 0))
    # 往回看三天（29、30、31 日）：29 日进罐的 FA-M2、30 日进罐的 FA-M3 都没有记录
    items = await missing()
    assert [(m["event_date"], m["batch_no"], m["tank_no"]) for m in items] == [
        ("2027-03-29", "FA-M2", "304A"),
        ("2027-03-30", "FA-M3", "302A"),
    ]
    assert todo.missing_alert_text(items) == (
        "【待补录】03-29、03-30 安排进罐的 FA-M2、FA-M3 没有进罐记录，也没登记原因"
    )

    # 补录了实际进罐时间，或按日期登记了原因：各自不再提醒
    await _actual(db_session, "FA-M2", datetime(2027, 3, 29, 21, 30))
    await _register(db_session, event_date=date(2027, 3, 30))
    assert await missing() == []

    assert todo.missing_alert_text([]) is None
    assert todo.change_alert_text([]) is None


async def test_build_todos_counts_each_kind(
    db_session: AsyncSession, clean_data: None
) -> None:
    await _archive(
        db_session, _rows(["FA-M0", "FA-M1", "FA-M2", "FA-M3"], [NOTE]), "v1"
    )
    # 新一版表通常带着原来的备注；少了 27 日的 FA-M0 和 30 日的 FA-M3
    await _archive(db_session, _rows(["", "FA-M1", "FA-M2", ""], [NOTE]), "v2")
    for index in range(3):
        await _actual(db_session, f"FA-R{index}", datetime(2027, 3, 20 + index, 8, 0))
    key = (await _drafts(db_session))[0]["note_key"]
    await todo.dismiss_note(
        db_session, product_code=PRODUCT, key=key, text=NOTE, user_id=None
    )
    await db_session.commit()

    payload = await todo.build_todos(db_session, product_code=PRODUCT, today=TODAY)

    assert payload["product_code"] == PRODUCT
    assert [c["batch_no"] for c in payload["changes"]] == ["FA-M0", "FA-M3"]
    # 29 日安排进罐的 FA-M2 没有记录；FA-M3 已从排产里减掉，不算漏录
    assert [m["batch_no"] for m in payload["missing"]] == ["FA-M2"]
    assert [d["status"] for d in payload["drafts"]] == ["dismissed"]
    assert payload["summary"] == {
        "draft_count": 0,
        "dismissed_draft_count": 1,
        "change_count": 2,
        "missing_count": 1,
    }


async def test_daily_summary_stops_asking_for_dismissed_changes(
    db_session: AsyncSession, clean_data: None
) -> None:
    await _archive(db_session, _rows(["FA-M0", "", "", ""]), "v1")
    await _archive(db_session, _rows(["", "", "", ""]), "v2")
    (change,) = await _open_changes(db_session)

    async def day_payload() -> dict:
        summary = await schedule_daily_service.build_daily_summary(
            db_session,
            product_code=PRODUCT,
            date_from=date(2027, 3, 27),
            date_to=date(2027, 3, 27),
            today=TODAY,
        )
        return summary["days"][0]

    before = await day_payload()
    assert (before["status"], before["changes"][0]["dismissed"]) == ("pending", False)

    await todo.dismiss_change(
        db_session, product_code=PRODUCT, change_id=UUID(change["id"]), user_id=None
    )
    await db_session.commit()

    after = await day_payload()
    # 变动仍在汇总里留痕，但不再算"待补录"
    assert after["changes"][0]["dismissed"] is True
    assert after["status"] != "pending"
    assert "（不用处理）" in schedule_daily_service._describe_change(
        after["changes"][0]
    )
    # 超出回看范围（两个月前）的变动不再追着提示
    assert await _open_changes(db_session, TODAY + timedelta(days=61)) == []


async def test_missing_change_and_foreign_product_are_rejected(
    db_session: AsyncSession, clean_data: None
) -> None:
    await _archive(db_session, _rows(["FA-M0", "", "", ""]), "v1")
    await _archive(db_session, _rows(["", "", "", ""]), "v2")
    (change,) = await _open_changes(db_session)

    with pytest.raises(todo.TodoNotFoundError):
        await todo.dismiss_change(
            db_session, product_code="DR", change_id=UUID(change["id"]), user_id=None
        )
    with pytest.raises(todo.TodoNotFoundError):
        await todo.dismiss_change(
            db_session,
            product_code=PRODUCT,
            change_id=UUID("33333333-3333-4333-8333-333333333333"),
            user_id=None,
        )
