"""排产变动记录：换表时自动比对新旧存档并落库（独立测试库）。

回归：过去每次上传 / 同步排产表只是生成一份新存档，今天少了一罐、哪一批挪了
都不会留下记录，事后查不到排产是从哪一版开始变的。
"""

from __future__ import annotations

from datetime import date
from uuid import UUID

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production import schedule_change_service, schedule_excel_service
from app.modules.production.schedule_change_models import ScheduleChangeEvent
from app.modules.production.schedule_excel_models import ScheduleExcelArchive
from tests.unit.test_schedule_excel_service import _dr_schedule_rows

PRODUCT = "DR"
# 本文件写入的存档都带这个文件名前缀，清理时只删这些
FILE_PREFIX = "排产变动测试-"

RANGE = {"date_from": date(2026, 4, 1), "date_to": date(2026, 4, 30)}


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
    await db_session.commit()


@pytest.fixture
async def clean_archives(db_session: AsyncSession):
    await _cleanup(db_session)
    yield
    await _cleanup(db_session)


async def _archive(
    db_session: AsyncSession,
    rows: list[list],
    name: str,
    *,
    history_fix: bool = False,
    history_fix_reason: str = "",
) -> tuple[ScheduleExcelArchive, dict]:
    return await schedule_excel_service.create_archive(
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
        history_fix=history_fix,
        history_fix_reason=history_fix_reason,
    )


async def _changes_of(
    db_session: AsyncSession, archive_id: UUID
) -> list[schedule_change_service.ChangeRow]:
    """某次存档产生的变动（按来源存档过滤，不受测试库里其他存档影响）。"""
    rows = await schedule_change_service.list_changes(
        db_session, product_code=PRODUCT, **RANGE
    )
    return [row for row in rows if row.event.source_archive_id == archive_id]


@pytest.mark.anyio
async def test_first_archive_has_nothing_to_compare(
    db_session: AsyncSession, clean_archives: None
) -> None:
    first, report = await _archive(
        db_session, _dr_schedule_rows(["", "B403", "", "", ""]), "第一版"
    )

    assert report["plan_changes"] == 0
    assert report["plan_change_skipped"] is False
    assert await _changes_of(db_session, first.id) == []


@pytest.mark.anyio
async def test_reupload_records_tank_and_batch_changes(
    db_session: AsyncSession, clean_archives: None
) -> None:
    """换表后：改了罐号的记「调整」，删掉的放罐记「减批」，并指向新存档。"""
    await _archive(db_session, _dr_schedule_rows(["", "B403", "", "", ""]), "第一版")
    new_rows = _dr_schedule_rows(["", "B404", "", "", ""])
    new_rows[7][3] = ""  # 取消 4/18 的放罐
    second, report = await _archive(
        db_session,
        new_rows,
        "第二版",
        history_fix=True,
        history_fix_reason="测试：按新表修正历史",
    )

    assert report["plan_changes"] == 2
    changes = await _changes_of(db_session, second.id)
    assert [
        (
            row.event.change_kind,
            row.event.stage,
            row.event.batch_no,
            row.event.event_date,
            row.event.tank_no,
            row.event.new_tank_no,
        )
        for row in changes
    ] == [
        ("moved", "ferment", "DR-26013", date(2026, 4, 5), "B403", "B404"),
        ("removed", "dump", "DR-26013", date(2026, 4, 18), "B404", None),
    ]
    # 产生时间 = 那次换表的存档时间
    assert {row.recorded_at for row in changes} == {second.created_at}


@pytest.mark.anyio
async def test_identical_reupload_records_nothing(
    db_session: AsyncSession, clean_archives: None
) -> None:
    rows = _dr_schedule_rows(["", "B403", "", "", ""])
    await _archive(db_session, rows, "第一版")
    again, report = await _archive(db_session, rows, "原样重传")

    assert report["plan_changes"] == 0
    assert await _changes_of(db_session, again.id) == []


@pytest.mark.anyio
async def test_comparison_failure_does_not_block_archive(
    db_session: AsyncSession, clean_archives: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """比对出错只记告警并标记跳过，排产表照常存档。"""

    def _boom(**_kwargs: object) -> list[object]:
        raise RuntimeError("排产表格式无法解析")

    monkeypatch.setattr(
        schedule_excel_service.schedule_change_service, "diff_archive_rows", _boom
    )
    await _archive(db_session, _dr_schedule_rows(["", "B403", "", "", ""]), "第一版")
    archive, report = await _archive(
        db_session, _dr_schedule_rows(["", "B404", "", "", ""]), "第二版"
    )

    assert archive.id is not None
    assert report["plan_change_skipped"] is True
    assert report["plan_changes"] == 0
    assert await _changes_of(db_session, archive.id) == []
