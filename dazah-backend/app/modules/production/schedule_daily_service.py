"""排产按日期汇总：一天一行，把安排、变动、异常登记放在一起看。

对某个产品的一段日期，逐天给出：

- 排产安排：最新存档里这一天计划了哪些批走哪一步（种子 / 二级种子 / 发酵 /
  倒罐 / 放罐），以及已被取消的安排；
- 排产变动：换表时记下的减批 / 调整 / 加批，以及是哪次换表、谁换的；
- 异常登记：这一天登记的异常；
- 状态：待补录（有变动还没登记原因）/ 已说明（变动都对上异常登记）/
  已登记（没有变动但有异常登记）/ 正常 / 无安排。

"对上"的口径：登记了批号的异常，按阶段 + 批号匹配，日期前后 7 天内都算；
只按日期登记的异常（没填批号）解释当天的全部变动，填了罐号时还要求罐号一致。
同一天同一批先减后又加回（或先加又取消）的，视为已恢复，不再提示补录。

只读：汇总不改排产、不改异常记录。
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from datetime import date, datetime, time
from typing import Any

import openpyxl
from openpyxl.utils import get_column_letter
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production import (
    fermentation_board_service,
    schedule_anomaly_service,
    schedule_change_service,
    schedule_tracking,
)
from app.modules.production.fa450_feishu import read_snapshot
from app.modules.production.fa450_reporting import reconcile_fa450
from app.modules.production.fermentation_batch_actual_models import (
    FermentationBatchActual,
)
from app.modules.production.lv_reporting import reconcile_lv
from app.modules.production.lv_workbook import LV_WORKBOOK
from app.modules.production.schedule_anomaly_models import ScheduleAnomalyRecord
from app.modules.production.schedule_anomaly_service import AnomalyRow
from app.modules.production.schedule_change_service import (
    ADDED,
    REMOVED,
    ChangeRow,
    PlanChange,
    to_plan_change,
)
from app.modules.production.schedule_excel_models import ScheduleExcelArchive
from app.modules.production.schedule_planned_events import (
    FERMENT,
    SEED,
    SEED_SECONDARY,
    STAGE_LABELS,
    PlannedEvent,
    ProductPlan,
    batch_matches,
    planned_events,
)

# 一次最多查三个月：按日期汇总逐天展开，范围再大前端也看不过来
MAX_RANGE_DAYS = 92
# 登记了批号的异常与变动的日期容差：异常常在发现当天登记，不一定是原安排日
BATCH_MATCH_WINDOW_DAYS = 7

STATUS_PENDING = "pending"
STATUS_EXPLAINED = "explained"
STATUS_REGISTERED = "registered"
STATUS_NORMAL = "normal"
STATUS_BLANK = "blank"

STATUS_LABELS: dict[str, str] = {
    STATUS_PENDING: "待补录",
    STATUS_EXPLAINED: "已说明",
    STATUS_REGISTERED: "已登记",
    STATUS_NORMAL: "正常",
    STATUS_BLANK: "无安排",
}

_MIDNIGHT = time(0, 0)


def _stage_matches(anomaly_stage: str | None, change_stage: str) -> bool:
    """异常登记的阶段与变动阶段是否对得上；未填阶段视为不限。"""
    if not anomaly_stage:
        return True
    if anomaly_stage == SEED:
        return change_stage in (SEED, SEED_SECONDARY)
    return anomaly_stage == change_stage


def anomaly_explains(anomaly: ScheduleAnomalyRecord, change: PlanChange) -> bool:
    """一条异常登记能否解释一处排产变动。"""
    if anomaly.batch_no:
        if not _stage_matches(anomaly.stage, change.stage):
            return False
        if not batch_matches(anomaly.batch_no, change.batch_no):
            return False
        gap = abs((anomaly.event_date - change.event_date).days)
        return gap <= BATCH_MATCH_WINDOW_DAYS
    # 只按日期登记：解释当天的全部变动；填了罐号时，原罐号或调整后的罐号一致即可
    if anomaly.event_date != change.event_date:
        return False
    tanks = {change.tank_no, change.new_tank_no} - {None, ""}
    return not anomaly.tank_no or anomaly.tank_no in tanks


def find_restored(changes: Sequence[ChangeRow]) -> set[int]:
    """同一天同阶段同批号先减后又加回（或先加又取消）：排产等于没变。

    返回这些变动的下标；它们保留在汇总里，但不再提示补录。
    输入须按发生日期、产生时间先后排列。
    """
    open_changes: dict[tuple[date, str, str], dict[str, int]] = {}
    restored: set[int] = set()
    for index, row in enumerate(changes):
        event = row.event
        if event.change_kind not in (REMOVED, ADDED):
            continue
        opposite = ADDED if event.change_kind == REMOVED else REMOVED
        waiting = open_changes.setdefault(
            (event.event_date, event.stage, event.batch_no), {}
        )
        if opposite in waiting:
            restored.add(waiting.pop(opposite))
            restored.add(index)
        else:
            waiting.setdefault(event.change_kind, index)
    return restored


def _clock(value: time | datetime | None) -> str | None:
    """时刻文本（HH:MM）；只有日期（00:00）或没有时刻时返回 None。"""
    moment = value.time() if isinstance(value, datetime) else value
    if moment is None or moment == _MIDNIGHT:
        return None
    return moment.strftime("%H:%M")


def _format_at(value: datetime | date | None) -> str:
    """排产表上的安排时刻：有时刻显示到分，只有日期的只显示日期。"""
    if value is None:
        return ""
    if isinstance(value, datetime) and value.time() != _MIDNIGHT:
        return value.strftime("%m-%d %H:%M")
    return value.strftime("%m-%d")


def _parse_at(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


async def _load_actuals(
    session: AsyncSession,
    *,
    product_code: str,
    batch_numbers: set[str],
    date_from: date,
    date_to: date,
) -> dict[str, FermentationBatchActual]:
    """按批号取实际生产记录（实际移种 / 放罐时刻），供汇总表对照安排。"""
    start = datetime.combine(date_from, time.min)
    end = datetime.combine(date_to, time.max)
    statement = select(FermentationBatchActual).where(
        FermentationBatchActual.product_code == product_code,
        FermentationBatchActual.is_deleted.is_(False),
    )
    if date_from != date.min or date_to != date.max:
        statement = statement.where(
            or_(
                FermentationBatchActual.batch_no.in_(batch_numbers),
                FermentationBatchActual.batch_no.contains("/"),
                FermentationBatchActual.dump_date.between(date_from, date_to),
                FermentationBatchActual.inoculated_at.between(start, end),
                FermentationBatchActual.dumped_at.between(start, end),
            )
        )
    rows = await session.execute(statement)
    actuals: dict[str, FermentationBatchActual] = {}
    for actual in rows.scalars():
        # 同批号优先取有实际移种时刻的那条
        known = actuals.get(actual.batch_no)
        if known is None or (actual.inoculated_at and not known.inoculated_at):
            actuals[actual.batch_no] = actual
    return actuals


def _is_explained(
    change: PlanChange, anomalies: Sequence[ScheduleAnomalyRecord]
) -> bool:
    return any(anomaly_explains(anomaly, change) for anomaly in anomalies)


def _plan_item(
    *,
    stage: str,
    batch_no: str,
    tank_no: str | None,
    at: time | datetime | None,
    change: dict[str, Any] | None,
    moved_from: str | None,
    actual: FermentationBatchActual | None,
    day: date,
    today: date,
) -> dict[str, Any]:
    """汇总表里的一条安排；实际时刻只对进发酵罐这一步有意义。"""
    is_ferment = stage == FERMENT
    inoculated_at = actual.inoculated_at if is_ferment and actual else None
    dumped_at = actual.dumped_at if is_ferment and actual else None
    cancelled = change is not None and change["change_kind"] == REMOVED
    return {
        "stage": stage,
        "stage_label": STAGE_LABELS.get(stage, stage),
        "batch_no": batch_no,
        "tank_no": tank_no or None,
        "planned_time": _clock(at),
        "change_kind": change["change_kind"] if change else None,
        "change_label": change["change_label"] if change else None,
        "moved_from": moved_from,
        "actual_inoculated_at": inoculated_at.isoformat() if inoculated_at else None,
        "actual_dumped_at": dumped_at.isoformat() if dumped_at else None,
        # 安排进罐的日子已经过去却没有实际记录：明确标成"未录入"，
        # 和"还没到时间"区分开；已取消的安排本来就不会有记录，不标
        "actual_missing": (
            is_ferment
            and not cancelled
            and day < today
            and not inoculated_at
            and not dumped_at
            and not (actual and (actual.dump_date or actual.yield_kg is not None))
        ),
        "yield_kg": actual.yield_kg if is_ferment and actual else None,
    }


def _sort_key(item: dict[str, Any]) -> tuple[str, str, str]:
    return (item["planned_time"] or "00:00", item["stage"], item["batch_no"])


def build_day(
    day: date,
    *,
    events: Sequence[PlannedEvent],
    changes: Sequence[dict[str, Any]],
    anomalies: Sequence[AnomalyRow],
    actuals: dict[str, FermentationBatchActual],
    moved_in: dict[tuple[str, str, date], datetime | None],
    today: date,
) -> dict[str, Any]:
    """组装一天：当前安排（带变动标记）+ 已取消的安排 + 变动 + 异常 + 状态。

    today 用于判断安排进罐的日子是否已经过去（过了却没有实际记录的标成未录入）。
    """
    changes_by_key: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for change in changes:
        changes_by_key.setdefault((change["stage"], change["batch_no"]), []).append(
            change
        )

    items: list[dict[str, Any]] = []
    present: set[tuple[str, str]] = set()
    for event in sorted(events, key=lambda item: item.sort_key):
        key = (event.stage, event.batch_no)
        present.add(key)
        markers = changes_by_key.get(key, [])
        marker = next(
            (item for item in markers if item["change_kind"] != REMOVED), None
        )
        moved_from = moved_in.get((event.stage, event.batch_no, day))
        items.append(
            _plan_item(
                stage=event.stage,
                batch_no=event.batch_no,
                tank_no=event.tank_no,
                at=event.planned_time,
                change=marker,
                moved_from=_format_at(moved_from) if moved_from else None,
                actual=actuals.get(event.batch_no),
                day=day,
                today=today,
            )
        )
    # 已被取消的安排不再出现在最新排产里：按变动记录补回当天（标为已取消）
    for change in changes:
        if change["change_kind"] != REMOVED:
            continue
        if (change["stage"], change["batch_no"]) in present:
            continue
        items.append(
            _plan_item(
                stage=change["stage"],
                batch_no=change["batch_no"],
                tank_no=change["tank_no"],
                at=_parse_at(change["old_at"]),
                change=change,
                moved_from=None,
                actual=None,
                day=day,
                today=today,
            )
        )
    items.sort(key=_sort_key)

    # 标记了"不用处理"的变动不再要求补录原因；全是这种变动的日子按没有变动算
    unresolved = [
        change
        for change in changes
        if not change["explained"]
        and not change["restored"]
        and not change.get("dismissed")
    ]
    still_open = any(not change.get("dismissed") for change in changes)
    if unresolved:
        status = STATUS_PENDING
    elif changes and still_open:
        status = STATUS_EXPLAINED
    elif anomalies:
        status = STATUS_REGISTERED
    elif items:
        status = STATUS_NORMAL
    else:
        status = STATUS_BLANK
    return {
        "date": day.isoformat(),
        "status": status,
        "status_label": STATUS_LABELS[status],
        "events": items,
        "changes": list(changes),
        "anomalies": [
            schedule_anomaly_service.serialize_anomaly(
                row.record,
                created_by_name=row.created_by_name,
                updated_by_name=row.updated_by_name,
            )
            for row in anomalies
        ],
    }


async def _historical_plan(
    session: AsyncSession, product_code: str
) -> tuple[ProductPlan, datetime | None]:
    """每个日期以最后一个覆盖该日的存档为准，空白安排也会覆盖旧版。"""
    archives = await session.stream(
        select(
            ScheduleExcelArchive.created_at,
            ScheduleExcelArchive.rows,
            ScheduleExcelArchive.product_code,
        )
        .where(
            ScheduleExcelArchive.product_code.in_(
                ("LV", "MV") if product_code == "LV" else (product_code,)
            ),
            ScheduleExcelArchive.is_deleted.is_(False),
        )
        .order_by(
            ScheduleExcelArchive.created_at.desc(), ScheduleExcelArchive.id.desc()
        )
        .execution_options(yield_per=1)
    )
    covered: set[date] = set()
    events: list[PlannedEvent] = []
    latest = None
    try:
        async for created_at, rows, archive_product in archives:
            parsed = planned_events(product_code, rows)
            if product_code in {"LV", "MV"}:
                filtered = tuple(
                    e
                    for e in parsed.events
                    if e.batch_no.startswith(product_code + "-")
                )
                if not filtered and product_code != archive_product:
                    continue
                parsed = ProductPlan(filtered, parsed.covered_dates)
            if latest is None:
                latest = created_at
            events.extend(e for e in parsed.events if e.planned_date not in covered)
            covered.update(parsed.covered_dates)
            covered.update(e.planned_date for e in parsed.events)
    finally:
        await archives.close()
    return ProductPlan(tuple(events), frozenset(covered)), latest


async def build_daily_summary(
    session: AsyncSession,
    *,
    product_code: str,
    date_from: date | None,
    date_to: date | None,
    today: date,
    include_actuals: bool = True,
    tank_history: bool = False,
) -> dict[str, Any]:
    """按日期范围逐日展示，不限日期或查罐号时合并历史存档中有记录的日期。

    today 为"今天"（调用方按业务时区给出），决定哪些安排日算已经过去。
    """
    if (date_from is None) != (date_to is None):
        raise ValueError("开始和结束日期必须同时填写或同时省略")
    all_dates = date_from is None and date_to is None
    use_archives = all_dates or tank_history
    if use_archives or product_code in {"LV", "MV"}:
        plan, uploaded_at = await _historical_plan(session, product_code)
    else:
        archive = await fermentation_board_service.load_latest_archive(
            session, product_code=product_code
        )
        plan = planned_events(product_code, archive.rows if archive else [])
        uploaded_at = archive.created_at if archive else None
    date_from = date_from or date.min
    date_to = date_to or date.max
    change_rows = await schedule_change_service.list_changes(
        session, product_code=product_code, date_from=date_from, date_to=date_to
    )
    # 异常登记可能早于或晚于被解释的变动日期。
    anomaly_rows = await schedule_anomaly_service.list_anomalies_for_export(
        session,
        product_code=product_code,
        date_from=date.fromordinal(
            max(1, date_from.toordinal() - BATCH_MATCH_WINDOW_DAYS)
        ),
        date_to=date.fromordinal(
            min(date.max.toordinal(), date_to.toordinal() + BATCH_MATCH_WINDOW_DAYS)
        ),
        limit=None if use_archives else schedule_anomaly_service.EXPORT_ROW_LIMIT,
    )
    anomalies = [anomaly_row.record for anomaly_row in anomaly_rows]
    restored = find_restored(change_rows)

    events_by_date: dict[date, list[PlannedEvent]] = {}
    for event in plan.events:
        events_by_date.setdefault(event.planned_date, []).append(event)
    actuals: dict[str, FermentationBatchActual] = {}
    details: dict[str, dict[str, Any]] = {}
    if include_actuals:
        actuals = await _load_actuals(
            session,
            product_code=product_code,
            date_from=date.min if product_code == "LV" else date_from,
            date_to=date.max if product_code == "LV" else date_to,
            batch_numbers={
                event.batch_no
                for event in plan.events
                if date_from <= event.planned_date <= date_to
            }
            | {change_row.event.batch_no for change_row in change_rows}
            | {a.batch_no for a in anomalies if a.batch_no},
        )

        if product_code == "LV":
            snapshot = await read_snapshot(session, layout=LV_WORKBOOK)
            actuals, details = reconcile_lv(actuals, plan.events, snapshot.rows)
        elif product_code == "FA" and actuals:
            details = reconcile_fa450(
                actuals, plan.events, await read_snapshot(session)
            )

    changes_by_date: dict[date, list[dict[str, Any]]] = {}
    # "挪到新日期"的原安排时刻：新日期那行据此标出从哪天挪来
    moved_in: dict[tuple[str, str, date], datetime | None] = {}
    for index, change_row in enumerate(change_rows):
        change = to_plan_change(change_row.event)
        payload = schedule_change_service.serialize_change(
            change, explained=_is_explained(change, anomalies)
        )
        payload["id"] = str(change_row.event.id)
        payload["recorded_at"] = (
            change_row.recorded_at.isoformat() if change_row.recorded_at else None
        )
        payload["recorded_by_name"] = change_row.recorded_by_name
        payload["restored"] = index in restored
        payload["dismissed"] = change_row.event.dismissed_at is not None
        changes_by_date.setdefault(change.event_date, []).append(payload)
        if (
            change.kind == schedule_change_service.MOVED
            and change.old_at is not None
            and change.new_at is not None
            and change.old_at.date() != change.new_at.date()
        ):
            moved_in[(change.stage, change.batch_no, change.new_at.date())] = (
                change.old_at
            )

    anomalies_by_date: dict[date, list[AnomalyRow]] = {}
    for anomaly_row in anomaly_rows:
        anomalies_by_date.setdefault(anomaly_row.record.event_date, []).append(
            anomaly_row
        )

    actual_by_member = {
        member: actual
        for number, actual in actuals.items()
        for member in fermentation_board_service._dr_split_batch(number)
    }
    actual_by_member.update(actuals)
    days: list[dict[str, Any]] = []
    if use_archives:
        recorded = set(events_by_date) | set(changes_by_date) | set(anomalies_by_date)
        for info in details.values():
            if info.get("source_date"):
                recorded.add(date.fromisoformat(info["source_date"]))
            if info["entry_date"]:
                recorded.add(info["entry_date"])
        for actual in actuals.values():
            if actual.inoculated_at:
                recorded.add(actual.inoculated_at.date())
            if actual.dumped_at:
                recorded.add(actual.dumped_at.date())
            elif actual.dump_date:
                recorded.add(actual.dump_date)
        dates = sorted(d for d in recorded if date_from <= d <= date_to)
        if all_dates:
            date_from, date_to = (dates[0], dates[-1]) if dates else (today, today)
    else:
        dates = [
            date.fromordinal(d)
            for d in range(date_from.toordinal(), date_to.toordinal() + 1)
        ]
    for day in dates:
        payload = build_day(
            day,
            events=events_by_date.get(day, []),
            changes=changes_by_date.get(day, []),
            anomalies=anomalies_by_date.get(day, []),
            actuals=actual_by_member,
            moved_in=moved_in,
            today=today,
        )
        if details:
            for item in payload["events"]:
                if item["stage"] != FERMENT:
                    continue
                info = details.get(item["batch_no"], {})
                if not item["actual_inoculated_at"] and info.get("entry_date"):
                    item["actual_inoculated_at"] = info["entry_date"].isoformat()
                    item["actual_missing"] = False
        if not include_actuals:
            for item in payload["events"]:
                item["actual_missing"] = False
        days.append(payload)
    batches = schedule_tracking.build_tracking(
        days,
        plan.events,
        actuals,
        date_from=date_from,
        date_to=date_to,
        details=details,
        all_dates=all_dates,
    )
    if not include_actuals:
        for batch in batches:
            batch["data_status"] = None
    counts: dict[str, int] = dict.fromkeys(STATUS_LABELS, 0)
    for item in days:
        counts[item["status"]] += 1
    in_range = sum(len(item["anomalies"]) for item in days)
    return {
        "product_code": product_code,
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "plan_uploaded_at": uploaded_at.isoformat() if uploaded_at else None,
        "days": days,
        "batches": batches,
        "summary": {
            "status_counts": counts,
            "pending_days": counts[STATUS_PENDING],
            "change_count": len(change_rows),
            "anomaly_count": in_range,
        },
    }


def _describe_event(item: dict[str, Any]) -> str:
    tank = f"（{item['tank_no']}）" if item.get("tank_no") else ""
    if item.get("change_kind") == REMOVED:
        return f"{item['stage_label']} {item['batch_no']}{tank}（已取消）"
    planned = f" {item['planned_time']}" if item.get("planned_time") else ""
    return f"{item['stage_label']} {item['batch_no']}{tank}{planned}"


def _describe_actual(item: dict[str, Any]) -> str:
    """ "实际进罐"列的一条：已录入的写实际时刻；过了安排日还没记录的标成未录入。

    还没到时间、或已取消的安排不写（返回空串，由调用方跳过）。
    """
    tank = f"（{item['tank_no']}）" if item.get("tank_no") else ""
    name = f"{item['stage_label']} {item['batch_no']}{tank}"
    inoculated = _format_at(_parse_at(item.get("actual_inoculated_at")))
    dumped = _format_at(_parse_at(item.get("actual_dumped_at")))
    if not inoculated and not dumped:
        return f"{name}：未录入" if item.get("actual_missing") else ""
    parts = [
        f"进罐 {inoculated}" if inoculated else "",
        f"放罐 {dumped}" if dumped else "",
    ]
    return f"{name}：" + "，".join(part for part in parts if part)


def _describe_change(change: dict[str, Any]) -> str:
    tank = f"（{change['tank_no']}）" if change.get("tank_no") else ""
    text = (
        f"{change['change_label']} {change['stage_label']} {change['batch_no']}{tank}"
    )
    if change.get("change_kind") == schedule_change_service.MOVED:
        old_at = _format_at(_parse_at(change.get("old_at")))
        new_at = _format_at(_parse_at(change.get("new_at")))
        text += f"：{old_at} → {new_at}"
        if change.get("new_tank_no"):
            text += f"（{change['new_tank_no']}）"
    if change.get("restored"):
        text += "（已恢复）"
    elif change.get("dismissed"):
        text += "（不用处理）"
    elif change.get("explained"):
        text += "（已说明）"
    else:
        text += "（未补录原因）"
    return text


def _describe_anomaly(anomaly: dict[str, Any]) -> str:
    parts = [anomaly["anomaly_type_label"]]
    if anomaly.get("stage_label"):
        parts.append(anomaly["stage_label"])
    if anomaly.get("batch_no"):
        parts.append(anomaly["batch_no"])
    if anomaly.get("tank_no"):
        parts.append(f"（{anomaly['tank_no']}）")
    who = anomaly.get("created_by_name") or "未知"
    when = (anomaly.get("created_at") or "")[:16].replace("T", " ")
    return " ".join(parts) + f"：{anomaly['reason']}（{who} {when}）"


def build_daily_workbook(days: Sequence[dict[str, Any]]) -> bytes:
    """把按日期汇总组装为 xlsx 字节流（导出用，单工作表）。"""
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    assert sheet is not None  # 新建工作簿必含默认工作表
    sheet.title = "排产按日期汇总"
    sheet.append(
        [
            "日期",
            "状态",
            "排产安排",
            "实际进罐",
            "排产变动",
            "异常登记",
            "实际放罐及产量",
            "进罐待补录",
        ]
    )
    for day in days:
        actual_lines = [
            text
            for item in day["events"]
            if item["stage"] == FERMENT and (text := _describe_actual(item))
        ]
        if "actuals" in day:
            actual_lines = [
                _actual_line(a) for a in day["actuals"] if a["stage"] == FERMENT
            ]
        sheet.append(
            [
                day["date"],
                day["status_label"],
                "\n".join(_describe_event(item) for item in day["events"]),
                "\n".join(actual_lines),
                "\n".join(_describe_change(change) for change in day["changes"]),
                "\n".join(_describe_anomaly(item) for item in day["anomalies"]),
                "\n".join(
                    _actual_line(a)
                    for a in day.get("actuals", [])
                    if a["stage"] == "dump"
                ),
                "\n".join(m["batch_no"] for m in day.get("missing", [])),
            ]
        )
    for column, width in (
        ("A", 12),
        ("B", 10),
        ("C", 36),
        ("D", 30),
        ("E", 40),
        ("F", 40),
    ):
        sheet.column_dimensions[column].width = width
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _actual_line(actual: dict[str, Any]) -> str:
    amount = actual.get("yield_kg")
    return f"{actual['batch_no']} {actual['at'].replace('T', ' ')}" + (
        f" · {amount:g} kg" if amount is not None else ""
    )


def build_batch_workbook(rows: Sequence[dict[str, Any]], *, has_turn: bool) -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    assert sheet is not None
    stages = [("种子", ("seed", "seed2")), ("发酵", ("ferment",))]
    if has_turn:
        stages.append(("倒罐", ("turn",)))
    stages.append(("放罐", ("dump",)))
    sheet.title = "按批次跟踪"
    sheet.append(
        [
            "批号",
            *(label for label, _ in stages),
            "实际进罐",
            "实际放罐",
            "放罐产量（kg）",
            "排产变动",
            "异常登记",
            "进罐待补录",
            "实绩罐号",
            "产量来源",
            "数据状态",
            "核对原因",
        ]
    )
    for row in rows:
        cells = [
            "\n".join(
                f"{e['batch_no']} {e['stage_label']} {e['date']} "
                f"{e['planned_time'] or ''} {e['tank_no'] or ''}".strip()
                for e in row["events"]
                if e["stage"] in keys
            )
            for _, keys in stages
        ]
        sheet.append(
            [
                row["batch_no"],
                *cells,
                row["inoculated_at"],
                row["dumped_at"],
                row["yield_kg"],
                "\n".join(map(_describe_change, row["changes"])),
                "\n".join(map(_describe_anomaly, row["anomalies"])),
                "\n".join(m["event_date"] for m in row["missing"]),
                "、".join(row.get("actual_tanks") or []),
                row.get("yield_source"),
                row.get("data_status"),
                row.get("review_reason"),
            ]
        )
    for col in range(1, sheet.max_column + 1):
        sheet.column_dimensions[get_column_letter(col)].width = 24
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()
