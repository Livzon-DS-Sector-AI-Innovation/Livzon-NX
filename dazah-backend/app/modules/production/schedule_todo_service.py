"""排产待处理事项：把"要人处理的事"集中列出来，处理后不再提示。

三类事项：

- 待确认的备注：最新一版排产表「备注」行里的减批备注草稿（见 schedule_notes）。
  登记成异常（记录带着备注标识）即算确认；看过觉得不用登记的可以忽略；
  登记后来又作废的，草稿重新出现。每条备注只提示一次：处理过就不再出现。
- 待处理的变动：换表 / 同步时记下、还没被异常登记说明、也没被标记"不用处理"
  的排产变动。同一天同一批的多次变动只列最新一处；登记了原因或标记不用处理
  后不再提示。只看最近两个月（更早的仍在按日期汇总里可查）。
- 待补录的进罐：日子已经过完、安排了进发酵罐却既没有实际进罐记录、也没人
  登记原因的批次。只对实际进罐有稳定记录的产品提醒，否则天天误报。

标记"不用处理" / 忽略只写各自的标记，不改排产、不改异常记录、不走审批。
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production import schedule_notes
from app.modules.production.fermentation_batch_actual_models import (
    FermentationBatchActual,
)
from app.modules.production.fermentation_board_service import (
    _dr_split_batch,
    load_latest_archive,
    matches_statin_product,
)
from app.modules.production.schedule_anomaly_models import ScheduleAnomalyRecord
from app.modules.production.schedule_anomaly_service import (
    ANOMALY_STAGE_LABELS,
    list_anomalies_for_export,
)
from app.modules.production.schedule_change_models import ScheduleChangeEvent
from app.modules.production.schedule_change_service import (
    ChangeRow,
    PlanChange,
    list_changes,
    serialize_change,
    to_plan_change,
)
from app.modules.production.schedule_daily_service import (
    BATCH_MATCH_WINDOW_DAYS,
    anomaly_explains,
    find_restored,
)
from app.modules.production.schedule_excel_models import ScheduleExcelArchive
from app.modules.production.schedule_note_models import ScheduleNoteDismissal
from app.modules.production.schedule_planned_events import FERMENT, planned_events

# 待处理的变动只看最近两个月：更早的没处理也不再追着提示
OPEN_CHANGE_LOOKBACK_DAYS = 60
# 一天结束后往回看三天：安排了进罐却没有任何记录的，提醒补录
MISSING_LOOKBACK_DAYS = 3
# 实际进罐要有稳定记录来源才提醒：近两个月至少录过这么多批的进罐时间
ACTUAL_SOURCE_WINDOW_DAYS = 60
ACTUAL_SOURCE_MIN_RECORDS = 3
# 备注原文入库上限（与忽略记录表的列宽一致）
NOTE_TEXT_MAX_LENGTH = 255

DRAFT_PENDING = "pending"
DRAFT_DISMISSED = "dismissed"
DRAFT_CONFIRMED = "confirmed"
DRAFT_STATUS_LABELS: dict[str, str] = {
    DRAFT_PENDING: "待确认",
    DRAFT_DISMISSED: "已忽略",
    DRAFT_CONFIRMED: "已登记",
}

MISSING = "missing"
_CHANGE_KEY = tuple[date, str, str]


class TodoNotFoundError(ValueError):
    """要处理的事项不存在或不属于当前产品（映射 404）。"""


class TodoValidationError(ValueError):
    """入参不合法（映射 400）。"""


def draft_label(stage: str | None) -> str | None:
    return ANOMALY_STAGE_LABELS.get(stage) if stage else None


def _draft_payload(draft: schedule_notes.NoteDraft, status: str) -> dict[str, Any]:
    return {
        "note_key": draft.note_key,
        "text": draft.text,
        "event_date": draft.event_date.isoformat() if draft.event_date else None,
        "tank_no": draft.tank_no,
        "stage": draft.stage,
        "stage_label": draft_label(draft.stage),
        "cut_count": draft.cut_count,
        "status": status,
        "status_label": DRAFT_STATUS_LABELS[status],
    }


async def list_note_drafts(
    session: AsyncSession, *, product_code: str
) -> list[dict[str, Any]]:
    """最新一版排产表里的减批备注草稿及各自的状态（已登记的不返回）。"""
    archive = await load_latest_archive(session, product_code=product_code)
    drafts = schedule_notes.extract_note_drafts(
        archive.rows if archive else [], product_code=product_code
    )
    keys = sorted({draft.note_key for draft in drafts})
    dismissed: set[str] = set()
    confirmed: dict[str, set[date]] = {}
    if keys:
        dismissed = set(
            (
                await session.scalars(
                    select(ScheduleNoteDismissal.note_key).where(
                        ScheduleNoteDismissal.product_code == product_code,
                        ScheduleNoteDismissal.note_key.in_(keys),
                        ScheduleNoteDismissal.is_deleted.is_(False),
                    )
                )
            ).all()
        )
        rows = await session.execute(
            select(ScheduleAnomalyRecord.note_key, ScheduleAnomalyRecord.event_date)
            .where(
                ScheduleAnomalyRecord.product_code == product_code,
                ScheduleAnomalyRecord.note_key.in_(keys),
                ScheduleAnomalyRecord.voided_at.is_(None),
                ScheduleAnomalyRecord.is_deleted.is_(False),
            )
            .distinct()
        )
        for key, event_date in rows.tuples().all():
            # 查询条件已限定 note_key 非空，这里的判断只是收窄类型
            if key is not None:
                confirmed.setdefault(key, set()).add(event_date)
    items: list[dict[str, Any]] = []
    for draft in drafts:
        days = confirmed.get(draft.note_key)
        if draft.note_key in dismissed:
            status = DRAFT_DISMISSED
        # 没读出日期的备注，登记了任意一条就算确认
        elif days is not None and (
            draft.event_date is None or draft.event_date in days
        ):
            status = DRAFT_CONFIRMED
        else:
            status = DRAFT_PENDING
        if status != DRAFT_CONFIRMED:
            items.append(_draft_payload(draft, status))
    return items


async def dismiss_note(
    session: AsyncSession,
    *,
    product_code: str,
    key: str,
    text: str,
    user_id: uuid.UUID | None,
) -> None:
    """忽略一条减批备注；之前忽略后又恢复的，重新记为忽略。"""
    if not key.strip():
        raise TodoValidationError("缺少备注标识")
    note_text = text.strip()
    if not note_text:
        raise TodoValidationError("缺少备注原文")
    row = await session.scalar(
        select(ScheduleNoteDismissal).where(
            ScheduleNoteDismissal.product_code == product_code,
            ScheduleNoteDismissal.note_key == key,
        )
    )
    if row is None:
        row = ScheduleNoteDismissal(
            product_code=product_code,
            note_key=key,
            note_text=note_text[:NOTE_TEXT_MAX_LENGTH],
            created_by=user_id,
            updated_by=user_id,
        )
        session.add(row)
    else:
        row.is_deleted = False
        row.updated_by = user_id
    await session.flush()


async def restore_note(session: AsyncSession, *, product_code: str, key: str) -> None:
    """把忽略掉的备注放回待确认。"""
    row = await session.scalar(
        select(ScheduleNoteDismissal).where(
            ScheduleNoteDismissal.product_code == product_code,
            ScheduleNoteDismissal.note_key == key,
            ScheduleNoteDismissal.is_deleted.is_(False),
        )
    )
    if row is None:
        raise TodoNotFoundError("该备注没有被忽略")
    row.is_deleted = True
    await session.flush()


async def list_open_changes(
    session: AsyncSession, *, product_code: str, today: date
) -> list[dict[str, Any]]:
    """还没处理的排产变动：没被异常登记说明、没标记不用处理、也不是减了又加回。"""
    since = today - timedelta(days=OPEN_CHANGE_LOOKBACK_DAYS)
    change_rows = await list_changes(
        session,
        product_code=product_code,
        date_from=since,
        date_to=today + timedelta(days=366),
    )
    # 异常多取前 7 天：登记日期可能早于被解释的变动日期
    anomaly_rows = await list_anomalies_for_export(
        session,
        product_code=product_code,
        date_from=since - timedelta(days=BATCH_MATCH_WINDOW_DAYS),
    )
    anomalies = [anomaly_row.record for anomaly_row in anomaly_rows]
    restored = find_restored(change_rows)
    # 同一天同一批的多次变动只留最新的一处，免得同步频繁的产品刷屏
    latest: dict[_CHANGE_KEY, tuple[ChangeRow, int]] = {}
    for index, change_row in enumerate(change_rows):
        event = change_row.event
        if index in restored or event.dismissed_at is not None:
            continue
        change = to_plan_change(event)
        if any(anomaly_explains(anomaly, change) for anomaly in anomalies):
            continue
        key = (event.event_date, event.stage, event.batch_no)
        previous = latest.get(key)
        latest[key] = (change_row, previous[1] + 1 if previous else 1)
    items: list[dict[str, Any]] = []
    for change_row, repeat in latest.values():
        payload = serialize_change(to_plan_change(change_row.event))
        payload["id"] = str(change_row.event.id)
        payload["recorded_at"] = (
            change_row.recorded_at.isoformat() if change_row.recorded_at else None
        )
        payload["recorded_by_name"] = change_row.recorded_by_name
        # 换表人为空的是自动同步进来的表
        payload["source_label"] = change_row.recorded_by_name or "自动同步"
        payload["repeat"] = repeat
        items.append(payload)
    items.sort(key=lambda item: (item["event_date"], item["batch_no"]))
    return items


async def _change_for_product(
    session: AsyncSession, product_code: str, change_id: uuid.UUID
) -> ScheduleChangeEvent:
    target = await session.get(ScheduleChangeEvent, change_id)
    if (
        target is None
        or target.is_deleted
        or target.product_code != product_code
        or not matches_statin_product(product_code, target.batch_no)
    ):
        raise TodoNotFoundError("该排产变动不存在")
    return target


async def dismiss_change(
    session: AsyncSession,
    *,
    product_code: str,
    change_id: uuid.UUID,
    user_id: uuid.UUID | None,
) -> None:
    """把一处变动标记为"不用处理"；同一天同一批已有的变动一并标记。

    以后这一批再变（新产生变动）仍会提示——只对这一次的变动不再提示。
    """
    target = await _change_for_product(session, product_code, change_id)
    siblings = (
        await session.scalars(
            select(ScheduleChangeEvent).where(
                ScheduleChangeEvent.product_code == product_code,
                ScheduleChangeEvent.event_date == target.event_date,
                ScheduleChangeEvent.stage == target.stage,
                ScheduleChangeEvent.batch_no == target.batch_no,
                ScheduleChangeEvent.is_deleted.is_(False),
                ScheduleChangeEvent.dismissed_at.is_(None),
            )
        )
    ).all()
    now = datetime.now(UTC)
    for event in siblings:
        event.dismissed_at = now
        event.dismissed_by = user_id
    await session.flush()


async def restore_change(
    session: AsyncSession, *, product_code: str, change_id: uuid.UUID
) -> None:
    """撤销"不用处理"，这处变动重新进入待处理。"""
    target = await _change_for_product(session, product_code, change_id)
    if target.dismissed_at is None:
        raise TodoValidationError("该排产变动没有被标记为不用处理")
    target.dismissed_at = None
    target.dismissed_by = None
    await session.flush()


async def list_missing_inoculations(
    session: AsyncSession,
    *,
    product_code: str,
    today: date,
    archive: ScheduleExcelArchive | None = None,
) -> list[dict[str, Any]]:
    """日子过完了、安排进罐却没有实际记录也没登记原因的批次。

    archive 传入已取到的最新存档可省一次查询（看板每 30 秒刷新时复用）。
    """
    if archive is None:
        archive = await load_latest_archive(session, product_code=product_code)
    if archive is None:
        return []
    # 实际进罐没有稳定记录来源的产品不提醒，否则天天误报
    recorded = await session.scalar(
        select(func.count())
        .select_from(FermentationBatchActual)
        .where(
            FermentationBatchActual.product_code == product_code,
            FermentationBatchActual.is_deleted.is_(False),
            FermentationBatchActual.inoculated_at.is_not(None),
            FermentationBatchActual.inoculated_at
            >= datetime.combine(
                today - timedelta(days=ACTUAL_SOURCE_WINDOW_DAYS), time.min
            ),
        )
    )
    if (recorded or 0) < ACTUAL_SOURCE_MIN_RECORDS:
        return []
    window_start = today - timedelta(days=MISSING_LOOKBACK_DAYS)
    due = [
        event
        for event in planned_events(product_code, archive.rows or []).events
        if event.stage == FERMENT and window_start <= event.planned_date < today
    ]
    if not due:
        return []
    actuals = await _recorded_batches(
        session,
        product_code=product_code,
        batch_numbers={event.batch_no for event in due},
    )
    anomaly_rows = await list_anomalies_for_export(
        session,
        product_code=product_code,
        date_from=window_start - timedelta(days=BATCH_MATCH_WINDOW_DAYS),
    )
    anomalies = [anomaly_row.record for anomaly_row in anomaly_rows]
    items: list[dict[str, Any]] = []
    for event in sorted(due, key=lambda item: (item.planned_date, item.batch_no)):
        if event.batch_no in actuals:
            continue
        # 登记了原因（按批号或按日期）的不再提醒
        wanted = PlanChange(
            MISSING, FERMENT, event.batch_no, event.planned_date, event.tank_no or None
        )
        if any(anomaly_explains(anomaly, wanted) for anomaly in anomalies):
            continue
        items.append(
            {
                "event_date": event.planned_date.isoformat(),
                "batch_no": event.batch_no,
                "tank_no": event.tank_no or None,
                "planned_time": (
                    event.planned_time.strftime("%H:%M") if event.planned_time else None
                ),
            }
        )
    return items


async def _recorded_batches(
    session: AsyncSession, *, product_code: str, batch_numbers: set[str]
) -> set[str]:
    """有实际进罐 / 放罐记录的批号。"""
    rows = await session.execute(
        select(FermentationBatchActual.batch_no)
        .where(
            FermentationBatchActual.product_code == product_code,
            FermentationBatchActual.is_deleted.is_(False),
            or_(
                FermentationBatchActual.batch_no.in_(batch_numbers),
                FermentationBatchActual.batch_no.contains("/"),
            ),
            or_(
                FermentationBatchActual.inoculated_at.is_not(None),
                FermentationBatchActual.dumped_at.is_not(None),
                FermentationBatchActual.dump_date.is_not(None),
                FermentationBatchActual.yield_kg.is_not(None),
            ),
        )
        .distinct()
    )
    return {
        member
        for batch in rows.scalars()
        for member in [batch, *_dr_split_batch(batch)]
    }


def change_alert_text(items: list[dict[str, Any]]) -> str | None:
    """看板播报：换表后还有变动没补录原因时提一句。"""
    if not items:
        return None
    days = sorted({item["event_date"] for item in items})
    shown = "、".join(day[5:] for day in days[:3])
    if len(days) > 3:
        shown = f"{days[0][5:]}～{days[-1][5:]}"
    latest = max((item["recorded_at"] or "" for item in items), default="")
    when = latest[5:16].replace("T", " ") if latest else ""
    who = next(
        (item["recorded_by_name"] for item in items if item["recorded_by_name"]), None
    )
    count = sum(item["repeat"] for item in items)
    # 没有换表人的是自动同步进来的表
    source = who or "自动同步"
    return f"【换表】{shown} 共 {count} 处排产变动待补录原因（{source} {when} 换的表）"


def missing_alert_text(items: list[dict[str, Any]]) -> str | None:
    """看板播报：有安排了进罐却没有任何记录、也没登记原因的批次。"""
    if not items:
        return None
    days = sorted({item["event_date"] for item in items})
    shown = "、".join(day[5:] for day in days)
    batches = [item["batch_no"] for item in items]
    listed = "、".join(batches[:3]) + (
        f" 等 {len(batches)} 批" if len(batches) > 3 else ""
    )
    return f"【待补录】{shown} 安排进罐的 {listed} 没有进罐记录，也没登记原因"


async def build_todos(
    session: AsyncSession, *, product_code: str, today: date
) -> dict[str, Any]:
    """待处理事项总览：待确认的备注、待处理的变动、待补录的进罐。"""
    drafts = await list_note_drafts(session, product_code=product_code)
    changes = await list_open_changes(session, product_code=product_code, today=today)
    missing = await list_missing_inoculations(
        session, product_code=product_code, today=today
    )
    return {
        "product_code": product_code,
        "drafts": drafts,
        "changes": changes,
        "missing": missing,
        "summary": {
            "draft_count": sum(1 for item in drafts if item["status"] == DRAFT_PENDING),
            "dismissed_draft_count": sum(
                1 for item in drafts if item["status"] == DRAFT_DISMISSED
            ),
            "change_count": sum(item["repeat"] for item in changes),
            "missing_count": len(missing),
        },
    }
