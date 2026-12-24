"""Read only selected FA fields. Never send workbook, user notes or ORM rows."""

import math
import re
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.modules.equipment.public_api import workshop_equipment_dates
from app.modules.production import insight_service as insights
from app.modules.production.batch_archive_models import BatchArchiveVersion as Archive
from app.modules.production.batch_archive_service import photo_access
from app.modules.production.daily_report_models import DailyReportVersion as Report
from app.modules.production.fa450_feishu import read_snapshot
from app.modules.production.fa450_reporting import reconcile_fa450
from app.modules.production.fermentation_batch_actual_models import (
    FermentationBatchActual as Actual,
)
from app.modules.production.fermentation_board_service import load_latest_archive
from app.modules.production.fermentation_models import FermentationRecord as Ledger
from app.modules.production.inquiry_model import NAMES
from app.modules.production.inquiry_schemas import (
    Dataset,
    InquiryAnswer,
    InquiryPeriod,
    InquiryPlan,
    InquiryStatistic,
    InquiryTable,
)
from app.modules.production.inquiry_schemas import (
    InquiryRow as Row,
)
from app.modules.production.insight_models import ProductionInsight as Record
from app.modules.production.insight_signals import BATCH, BEIJING, TANK
from app.modules.production.ipc_photo_models import IpcPhotoBatch as Photo
from app.modules.production.overview_visibility import PRODUCT_NAMES
from app.modules.production.schedule_anomaly_models import (
    ScheduleAnomalyRecord as Anomaly,
)
from app.modules.production.schedule_change_models import ScheduleChangeEvent as Change
from app.modules.production.schedule_planned_events import (
    DUMP,
    FERMENT,
    STAGE_LABELS,
    planned_dumps,
    planned_events,
)

NOTES: dict[Dataset, str] = {
    "ledger": "按手工台账进罐日期统计罐产，不与正式填报或飞书实绩相加。",
    "output": "按实际放罐日统计，含零产量。罐号取自 450 实绩，缺失时不按计划归罐。",
    "schedule": "按最新有效排产表中的阶段统计，同一批可有多个阶段。",
    "missing": "到计划时刻未登记才计入。仅有日期的次日计入。重复排产单独核查。",
    "anomaly": "按发生日统计发酵工段有效登记，不含已作废及未明确工段的记录。",
    "changes": "按变动涉及日统计历次换表记录，调整按原安排日统计。",
    "daily": "仅统计 FA 单产品已归档日报，每天取最新版本，未归档日不计入。",
    "photo": "按最后上传日统计照片批次，不识别照片内容。",
    "archive": "按最新归档日统计，每批仅取最新版本。",
    "equipment": "仅列 FA 排产关联罐的未恢复停机及检修日期，不判定批次影响。",
    "experience": "仅列当前可见、已复核的经验，按事项日期统计。",
    "fa450": "取最新同步实绩，按交接放罐日或登记放罐日。无日期的仅在不限日期时显示。",
}


async def available(db: AsyncSession, auth: insights.Access) -> list[Dataset]:
    # access() already enforced the 103 FA fermentation page and overview.
    keys: list[Dataset] = [
        "output",
        "schedule",
        "missing",
        "fa450",
        "experience",
        "ledger",
    ]
    if "anomaly" in auth.sources:
        keys.extend(["anomaly", "daily", "archive", "changes"])
    if "equipment" in auth.sources:
        keys.append("equipment")
    if await photo_access(db, auth.actor, "FA"):
        keys.append("photo")
    return keys


def tank(value: str | None) -> str:
    return value.upper() if value and TANK.fullmatch(value) else ""


def output_row(actual: Actual, actual_tank: str = "") -> Row:
    return Row(
        day=actual.dumped_at.date() if actual.dumped_at else actual.dump_date,
        batch=actual.batch_no,
        tank=actual_tank,
        kind="已登记",
        kg=actual.yield_kg,
        detail=actual.dumped_at.strftime("%H:%M") if actual.dumped_at else "",
    )


def _amount(value: object) -> float | None:
    if (
        type(value) in (int, float)
        and isinstance(value, (int, float))
        and math.isfinite(value)
    ):
        return float(value)
    return None


async def _production(
    db: AsyncSession,
    auth: insights.Access,
    plan: InquiryPlan,
    now: datetime,
    rows: dict[Dataset, list[Row]],
) -> None:
    archive = await load_latest_archive(db, "FA")
    cells = archive.rows if archive else []
    try:
        events = [
            e
            for e in planned_events("FA", cells).events
            if BATCH.fullmatch(e.batch_no) and e.stage != DUMP
        ]
        events.extend(
            e for e in planned_dumps("FA", cells) if BATCH.fullmatch(e.batch_no)
        )
    except (ValueError, IndexError, TypeError, AttributeError, OverflowError):
        raise HTTPException(409, "排产表解析失败，请先检查排产存档") from None
    actuals: dict[str, Actual] = {}
    if set(plan.datasets) & {"output", "fa450", "missing"}:
        found = await db.scalars(
            select(Actual)
            .options(
                load_only(
                    Actual.batch_no,
                    Actual.dumped_at,
                    Actual.dump_date,
                    Actual.yield_kg,
                    raiseload=True,
                )
            )
            .where(Actual.product_code == "FA", Actual.is_deleted.is_(False))
            .order_by(Actual.created_at.desc(), Actual.batch_no.desc())
        )
        actuals = {a.batch_no: a for a in found if BATCH.fullmatch(a.batch_no)}
    if set(plan.datasets) & {"output", "fa450"}:
        snapshot = await read_snapshot(db)
        # Include independent 450 lots as comparison keys only. These placeholders
        # are transient, never flushed and never counted as registered output.
        comparison = dict(actuals)
        if "fa450" in plan.datasets:
            linked = {snapshot.links.get(key, key) for key in actuals}
            reverse = {v: k for k, v in snapshot.links.items() if BATCH.fullmatch(k)}
            for raw in snapshot.rows:
                if raw.section != "summary" or raw.batch in linked:
                    continue
                if not (
                    BATCH.fullmatch(raw.batch)
                    or re.fullmatch(r"30[234]A-[0-9]{1,10}", raw.batch)
                ):
                    continue
                key = reverse.get(raw.batch, raw.batch)
                comparison.setdefault(key, Actual(product_code="FA", batch_no=key))
        details = reconcile_fa450(comparison, events, snapshot)
        for number, actual in comparison.items():
            info = details.get(number, {})
            tanks = info.get("actual_tanks") or []
            item = output_row(actual, tank(tanks[0]) if len(tanks) == 1 else "")
            if _amount(actual.yield_kg) is not None:
                rows["output"].append(item)
            if info:
                rows["fa450"].append(
                    Row(
                        day=info.get("source_date") or item.day,
                        batch=number,
                        tank=item.tank,
                        kg=_amount(info.get("source_kg")),
                        kind=info.get("review_reason")
                        or ("已关联" if number in actuals else "未关联登记"),
                        detail=f"登记 {item.kg:g} kg"
                        if item.kg is not None
                        else "未登记",
                    )
                )
    # Match the board: ambiguous plans need review before judging a missing entry.
    dump_counts = Counter(e.batch_no for e in events if e.stage == DUMP)
    for e in events:
        if not plan.stage or plan.stage == e.stage:
            rows["schedule"].append(
                Row(
                    day=e.planned_date,
                    batch=e.batch_no,
                    tank=tank(e.tank_no),
                    kind=STAGE_LABELS[e.stage],
                    detail=e.at.strftime("%H:%M") if e.planned_time else "时刻未定",
                )
            )
        if (
            e.stage == DUMP
            and dump_counts[e.batch_no] == 1
            and (
                e.at <= now.replace(tzinfo=None)
                if e.planned_time
                else e.planned_date < now.date()
            )
        ):
            registered = actuals.get(e.batch_no)
            if registered is None or registered.yield_kg is None:
                rows["missing"].append(
                    Row(
                        day=e.planned_date,
                        batch=e.batch_no,
                        tank=tank(e.tank_no),
                        kind="未登记",
                    )
                )
    if "equipment" in plan.datasets:
        related = {
            tank(e.tank_no)
            for e in events
            if e.stage in (FERMENT, DUMP) and tank(e.tank_no)
        }
        stops, repairs = await workshop_equipment_dates(
            db, auth.actor, "103", related, date(1900, 1, 1)
        )
        if len(stops) >= 500 or len(repairs) >= 2000:
            raise HTTPException(422, "设备记录超过查询上限，请到设备管理核查")
        rows["equipment"].extend(
            Row(day=at.astimezone(BEIJING).date(), tank=name, kind="停机中")
            for name, at in stops
        )
        rows["equipment"].extend(
            Row(day=day, tank=name, kind="检修") for name, day in repairs
        )


async def _history(
    db: AsyncSession,
    auth: insights.Access,
    plan: InquiryPlan,
    rows: dict[Dataset, list[Row]],
) -> None:
    if "ledger" in plan.datasets:
        records_fa = await db.execute(
            select(
                Ledger.entry_date,
                Ledger.discharge_date,
                Ledger.batch_no,
                Ledger.fermenter,
                Ledger.status,
                Ledger.tank_yield,
            ).where(
                Ledger.product_name == PRODUCT_NAMES["FA"], Ledger.is_deleted.is_(False)
            )
        )
        for start, finish, lot, unit, state, amount in records_fa:
            if BATCH.fullmatch(lot) or re.fullmatch(r"30[234]A-[0-9]{1,10}", lot):
                rows["ledger"].append(
                    Row(
                        day=start,
                        batch=lot,
                        tank=tank(unit),
                        kind={
                            "in_progress": "发酵中",
                            "completed": "已完成",
                            "abnormal": "异常",
                        }.get(state, "待核对"),
                        kg=_amount(amount),
                        detail=f"放罐 {finish}" if finish else "",
                    )
                )
    stages = [plan.stage] if plan.stage else list(STAGE_LABELS)
    if "anomaly" in plan.datasets:
        kinds = {
            "delayed": "延后",
            "reduced": "减批",
            "reseeded": "补种",
            "contamination": "染菌",
            "discarded": "弃种",
        }
        records = await db.execute(
            select(
                Anomaly.event_date,
                Anomaly.batch_no,
                Anomaly.tank_no,
                Anomaly.stage,
                Anomaly.anomaly_type,
            ).where(
                Anomaly.product_code == "FA",
                Anomaly.is_deleted.is_(False),
                Anomaly.voided_at.is_(None),
                Anomaly.stage.in_(stages),
            )
        )
        for day, batch, number, stage, kind in records:
            if not batch or BATCH.fullmatch(batch):
                rows["anomaly"].append(
                    Row(
                        day=day,
                        batch=batch or "",
                        tank=tank(number),
                        kind=kinds.get(kind, "其他"),
                        detail=STAGE_LABELS[stage or ""],
                    )
                )
    if "changes" in plan.datasets:
        changes = await db.execute(
            select(
                Change.event_date,
                Change.batch_no,
                Change.tank_no,
                Change.stage,
                Change.change_kind,
                Change.new_tank_no,
            ).where(
                Change.product_code == "FA",
                Change.is_deleted.is_(False),
                Change.stage.in_(stages),
            )
        )
        for day, batch, number, stage, kind, new in changes:
            if BATCH.fullmatch(batch):
                rows["changes"].append(
                    Row(
                        day=day,
                        batch=batch,
                        tank=tank(number) or tank(new),
                        kind={"added": "加批", "removed": "减批", "moved": "调整"}.get(
                            kind, "变动"
                        ),
                        detail=STAGE_LABELS[stage]
                        + (" → " + tank(new) if tank(new) else ""),
                    )
                )
    if "daily" in plan.datasets:
        daily = await db.execute(
            select(Report.report_date, Report.version, Report.content["items"][0])
            .where(Report.products == "FA", Report.is_deleted.is_(False))
            .distinct(Report.report_date)
            .order_by(Report.report_date, Report.version.desc())
        )
        for day, version, entry in daily:
            if isinstance(entry, dict) and entry.get("product") == "FA":
                rows["daily"].append(
                    Row(
                        day=day,
                        kind="已归档",
                        kg=_amount(entry.get("output")),
                        detail=f"版本 {version}",
                    )
                )
    if "archive" in plan.datasets:
        archived = await db.execute(
            select(Archive.created_at, Archive.batch_no, Archive.version)
            .where(Archive.product == "FA", Archive.is_deleted.is_(False))
            .distinct(Archive.batch_no)
            .order_by(Archive.batch_no, Archive.version.desc())
        )
        for at, batch, version in archived:
            if BATCH.fullmatch(batch):
                rows["archive"].append(
                    Row(
                        day=at.astimezone(BEIJING).date(),
                        batch=batch,
                        kind="已归档",
                        detail=f"版本 {version}",
                    )
                )
    if "photo" in plan.datasets:
        photos = await db.execute(
            select(Photo.last_uploaded_at, Photo.batch_no, Photo.archived_at).where(
                Photo.product_code == "FA", Photo.is_deleted.is_(False)
            )
        )
        for at, batch, archived_at in photos:
            if BATCH.fullmatch(batch):
                rows["photo"].append(
                    Row(
                        day=at.astimezone(BEIJING).date(),
                        batch=batch,
                        kind="已归档" if archived_at else "未归档",
                    )
                )
    if "experience" in plan.datasets:
        accepted = await db.scalars(
            insights._records(auth).where(Record.state == "accepted")
        )
        for record in accepted:
            item = insights._restore(record)
            s = item.signal
            batch = s.target if BATCH.fullmatch(s.target) else ""
            rows["experience"].append(
                Row(
                    day=s.day,
                    batch=batch,
                    tank="" if batch else tank(s.target),
                    kind=s.kind,
                    detail=item.reviews[-1].outcome if item.reviews else "已复核",
                )
            )


def _stats(label: str, items: list[Row]) -> InquiryStatistic:
    nums = [Decimal(str(r.kg)) for r in items if r.kg is not None]
    total = sum(nums, Decimal(0))
    return InquiryStatistic(
        label=label,
        count=len(items),
        total=float(total) if nums else None,
        average=float(round(total / len(nums), 2)) if nums else None,
    )


def _label(row: Row, group: str) -> str:
    if group in ("day", "month", "year"):
        return (
            row.day.isoformat()[: {"day": 10, "month": 7, "year": 4}[group]]
            if row.day
            else "无日期"
        )
    return {"tank": row.tank, "batch": row.batch, "type": row.kind}[group] or "未关联"


def summarize(
    source: Dataset,
    data: list[Row],
    plan: InquiryPlan,
    interval: InquiryPeriod,
    comparison: bool,
    *,
    by_entry: bool = False,
) -> InquiryTable:
    items = [
        r
        for r in data
        if (not interval.start or (r.day and r.day >= interval.start))
        and (not interval.end or (r.day and r.day <= interval.end))
        and (not plan.tanks or r.tank in plan.tanks)
        and (not plan.batches or r.batch in plan.batches)
    ]
    note = NOTES[source]
    if by_entry:
        # The output query is already ordered by creation. Filter before limiting.
        note = (
            "按有产量的台账记录创建时间倒序，补录时间可能不同。日期列为实际放罐日。"
            + note
        )
    elif source == "output":
        items.sort(key=lambda r: (r.day or date.min, r.detail, r.batch), reverse=True)
    else:
        items.sort(
            key=lambda r: (r.day or date.min, r.batch, r.tank, r.kind, r.detail),
            reverse=True,
        )
    if plan.order != "recent" and source in ("output", "daily", "fa450", "ledger"):
        items = sorted(
            [r for r in items if r.kg is not None],
            key=lambda r: r.kg or 0,
            reverse=plan.order == "highest",
        )
    items = items[: plan.latest]
    groups: dict[str, list[Row]] = defaultdict(list)
    for item in items:
        groups[_label(item, plan.group)].append(item)
    labels = list(groups)[:120]
    if plan.group in ("day", "month", "year"):
        labels.sort()
    elif plan.group == "batch" and plan.order == "recent":
        labels.reverse()
    period = f"{interval.start or '最早'} 至 {interval.end or '最新'}"
    return InquiryTable(
        source=source,
        name=NAMES[source],
        comparison=comparison,
        note=note,
        stats=_stats(period, items),
        groups=[_stats(k, groups[k]) for k in labels],
        group_count=len(groups),
        rows=items[:100],
    )


_REMOVE = r"(?:排除|去掉|扣除|剔除|不含|不算)"
_FA_NUMBER = r"FA-?[0-9]{4,10}(?![A-Z0-9])"
_NUMBERS = rf"{_FA_NUMBER}(?:(?:和|及|、|,|，){_FA_NUMBER})*"
_EXCLUSION = re.compile(
    rf"{_REMOVE}(?:批号(?:为)?)?({_NUMBERS})|({_NUMBERS})(?:这[一几]批)?{_REMOVE}"
)


def _excluded_batches(question: str) -> set[str]:
    text = "".join(question.upper().split())
    if (
        re.search(rf"(?:不要|不用|不必|别|不){_REMOVE}", text)
        or re.search(
            r"同期|对比|同比|环比|[年月周天]|[0-9]日|\d{4}-\d|换成|改查|改为|"
            r"罐号|[0-9][A-Z]罐?|异常|设备|日报|排产|漏报|检修|档案|飞书|照片",
            text,
        )
        or not re.search(
            r"上(?:一轮|次|面)|之前|刚才|这[一二两三四五六七八九十\d]*批|剩|"
            rf"其他条件不变|保持不变|^(?:请|那|再|帮我)*{_REMOVE}",
            text,
        )
    ):
        return set()
    return {
        batch
        for match in _EXCLUSION.finditer(text)
        for batch in BATCH.findall(match[1] or match[2])
    }


def exclude_previous(
    previous: InquiryAnswer, question: str
) -> tuple[InquiryPlan, list[InquiryTable]] | None:
    """Subtract explicit batches from the user's snapshot, without refilling top N."""
    if (
        previous.plan.datasets != ["output"]
        or previous.plan.compare
        or len(previous.tables) != 1
        or previous.tables[0].source != "output"
        or previous.tables[0].comparison
    ):
        return None
    removed = _excluded_batches(question)
    if not removed:
        return None
    table = previous.tables[0]
    if len(table.rows) != table.stats.count:
        raise HTTPException(422, "上一轮明细不完整，请先缩小范围再排除批次")
    if not removed.issubset({r.batch for r in table.rows}):
        raise HTTPException(422, "要排除的批号不在上轮结果中，请核对批号")
    remaining = [r for r in table.rows if r.batch not in removed]
    # Keep the original grouping and dates without reselecting older batches.
    scoped = previous.plan.model_copy(deep=True)
    scoped.latest = None
    scoped.batches = [r.batch for r in remaining] if len(remaining) <= 30 else []
    result = summarize("output", remaining, scoped, scoped, False)
    result.note = (
        f"按上一轮 {table.stats.count} 批的快照排除 {', '.join(sorted(removed))}。"
        + NOTES["output"]
    )
    return scoped, [result]


async def query(
    db: AsyncSession,
    auth: insights.Access,
    plan: InquiryPlan,
    now: datetime,
    *,
    question: str = "",
) -> list[InquiryTable]:
    rows: dict[Dataset, list[Row]] = defaultdict(list)
    if set(plan.datasets) & {"output", "schedule", "missing", "equipment", "fa450"}:
        await _production(db, auth, plan, now, rows)
    await _history(db, auth, plan, rows)
    tables = []
    for source in plan.datasets:
        by_entry = (
            source == "output"
            and plan.order == "recent"
            and bool(
                re.search(r"最[近新](?:一次|新)?(?:登记|录入|填报|提交)", question)
            )
        )
        tables.append(
            summarize(source, rows[source], plan, plan, False, by_entry=by_entry)
        )
        if plan.compare:
            tables.append(
                summarize(
                    source, rows[source], plan, plan.compare, True, by_entry=by_entry
                )
            )
    return tables
