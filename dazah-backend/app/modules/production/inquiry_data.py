"""Read only authorized product fields. Never send workbook, user notes or ORM rows."""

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
from app.modules.production.fermentation_board_service import (
    _dr_split_batch,
    load_latest_archive,
)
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
from app.modules.production.insight_scope import FA
from app.modules.production.insight_signals import BEIJING, TANK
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
    "statin": "飞书实绩仅用于核对，不能与平台产量相加。未明确归罐的记录单列。",
    "receipts": "按提炼接收记录统计，不能与放罐产量相加。",
    "extract_plan": "按计划归属月统计提炼计划（kg），不含发酵计划或批数。",
    "reported": "产销计划表填报的实际完成量，与仓储入库分列。",
    "finished": "按仓储入库总账的入库日期统计，不能与明细重复相加。",
    "confirmed": "按入库日期统计已确认明细，同批多笔按批号分组汇总。",
    "unconfirmed": "仓储待确认记录，不计入实际入库和完成率。",
    "flow": "每批一行，按指令日期筛选。所有节点均为计划，实际入库以仓储确认为准。",
    "inbound": "只统计仓储已确认入库的批次，按批汇总并取最后一次确认入库日。",
    "ledger": "按手工台账进罐日期统计罐产，不与正式填报或飞书实绩相加。",
    "output": "按实际放罐日统计，含零产量。复合批计一次，不按计划推断实际罐号。",
    "schedule": "按最新有效排产表中的阶段统计，同一批可有多个阶段。",
    "missing": "到计划时刻未登记才计入。仅有日期的次日计入。重复排产单独核查。",
    "anomaly": "按发生日统计发酵工段有效登记，不含已作废及未明确工段的记录。",
    "changes": "按变动涉及日统计历次换表记录，调整按原安排日统计。",
    "daily": "仅统计当前单产品已归档日报，每天取最新版本，未归档日不计入。",
    "photo": "按最后上传日统计照片批次，不识别照片内容。",
    "archive": "按最新归档日统计，每批仅取最新版本。",
    "equipment": "仅列本产品 排产关联罐的未恢复停机及检修日期，不判定批次影响。",
    "experience": "仅列当前可见、已复核的经验，按事项日期统计。",
    "fa450": "取最新同步实绩，按交接放罐日或登记放罐日。无日期的仅在不限日期时显示。",
}


async def available(db: AsyncSession, auth: insights.Access) -> list[Dataset]:
    scope = auth.scope
    if scope.stage == "extraction":
        from app.modules.production.insight_extraction import extraction_datasets

        return extraction_datasets(scope)
    if scope.stage == "premix":
        return ["flow", "inbound", "experience"]
    keys: list[Dataset] = [
        "output",
        "schedule",
        "missing",
        "experience",
        "ledger",
    ]
    if scope == FA:
        keys.append("fa450")
    elif scope.product in {"MV", "LV"}:
        keys.append("statin")
    if scope.product == "LN":
        keys.remove("schedule")
        keys.remove("missing")
    if "anomaly" in auth.sources:
        keys.extend(["anomaly", "daily", "archive", "changes"])
    if "equipment" in auth.sources and scope.product != "LN":
        keys.append("equipment")
    if await photo_access(db, auth.actor, scope.product):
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
    scope = getattr(auth, "scope", FA)
    archive = await load_latest_archive(db, scope.product)
    cells = archive.rows if archive else []
    try:
        events = [
            e
            for e in planned_events(scope.product, cells).events
            if scope.batch.fullmatch(e.batch_no) and e.stage != DUMP
        ]
        events.extend(
            e
            for e in planned_dumps(scope.product, cells)
            if scope.batch.fullmatch(e.batch_no)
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
            .where(Actual.product_code == scope.product, Actual.is_deleted.is_(False))
            .order_by(Actual.created_at.desc(), Actual.batch_no.desc())
        )
        actuals = {a.batch_no: a for a in found if scope.batch.fullmatch(a.batch_no)}
    if scope != FA and set(plan.datasets) & {"output", "statin"}:
        from app.modules.production.insight_sources import statin_rows

        if scope.product in {"MV", "LV"}:
            rows["statin"] = await statin_rows(db, scope, actuals, events)
        tanks_by_batch = {r.batch: r.tank for r in rows["statin"]}
        rows["output"].extend(
            output_row(a, tanks_by_batch.get(a.batch_no, ""))
            for a in actuals.values()
            if _amount(a.yield_kg) is not None
        )
    elif set(plan.datasets) & {"output", "fa450"}:
        snapshot = await read_snapshot(db)
        # Include independent 450 lots as comparison keys only. These placeholders
        # are transient, never flushed and never counted as registered output.
        comparison = dict(actuals)
        if "fa450" in plan.datasets:
            linked = {snapshot.links.get(key, key) for key in actuals}
            reverse = {
                v: k for k, v in snapshot.links.items() if scope.batch.fullmatch(k)
            }
            for raw in snapshot.rows:
                if raw.section != "summary" or raw.batch in linked:
                    continue
                if not (
                    scope.batch.fullmatch(raw.batch)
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
    reported = {
        part
        for key, actual in actuals.items()
        if actual.yield_kg is not None
        for part in [key, *_dr_split_batch(key)]
    }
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
            if e.batch_no not in reported:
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
            db, auth.actor, scope.workshop, related, date(1900, 1, 1)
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
    scope = getattr(auth, "scope", FA)
    if "ledger" in plan.datasets:
        records = await db.execute(
            select(
                Ledger.entry_date,
                Ledger.discharge_date,
                Ledger.batch_no,
                Ledger.fermenter,
                Ledger.status,
                Ledger.tank_yield,
            ).where(
                Ledger.product_name == PRODUCT_NAMES[scope.product],
                Ledger.is_deleted.is_(False),
            )
        )
        for start, finish, lot, unit, state, amount in records:
            if scope.batch.fullmatch(lot) or (
                scope == FA and re.fullmatch(r"30[234]A-[0-9]{1,10}", lot)
            ):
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
                Anomaly.product_code == scope.product,
                Anomaly.is_deleted.is_(False),
                Anomaly.voided_at.is_(None),
                Anomaly.stage.in_(stages),
            )
        )
        for day, batch, number, stage, kind in records:
            if not batch or scope.batch.fullmatch(batch):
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
                Change.product_code == scope.product,
                Change.is_deleted.is_(False),
                Change.stage.in_(stages),
            )
        )
        for day, batch, number, stage, kind, new in changes:
            if scope.batch.fullmatch(batch):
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
            .where(Report.products == scope.product, Report.is_deleted.is_(False))
            .distinct(Report.report_date)
            .order_by(Report.report_date, Report.version.desc())
        )
        for day, version, entry in daily:
            if isinstance(entry, dict) and entry.get("product") == scope.product:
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
            .where(Archive.product == scope.product, Archive.is_deleted.is_(False))
            .distinct(Archive.batch_no)
            .order_by(Archive.batch_no, Archive.version.desc())
        )
        for at, batch, version in archived:
            if scope.batch.fullmatch(batch):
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
                Photo.product_code == scope.product, Photo.is_deleted.is_(False)
            )
        )
        for at, batch, archived_at in photos:
            if scope.batch.fullmatch(batch):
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
            batch = s.target if scope.batch.fullmatch(s.target) else ""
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
    periods: dict[date, date] | None = None,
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
    if source in {"schedule", "missing"} and any(
        r.batch.startswith("DR-") for r in items
    ):
        note += "仅列 DR 正式编号，不含中试、ZS 编号。"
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
    if plan.order != "recent" and source in (
        "output",
        "daily",
        "fa450",
        "ledger",
        "statin",
        "inbound",
        "receipts",
        "extract_plan",
        "reported",
        "confirmed",
        "unconfirmed",
        "finished",
    ):
        items = sorted(
            [r for r in items if r.kg is not None],
            key=lambda r: r.kg or 0,
            reverse=plan.order == "highest",
        )
    items = items[: plan.latest]
    groups: dict[str, list[Row]] = defaultdict(list)
    for item in items:
        label = _label(item, plan.group)
        if (
            periods
            and item.day
            and item.day in periods
            and plan.group in {"month", "year"}
        ):
            label = periods[item.day].isoformat()[: 7 if plan.group == "month" else 4]
        groups[label].append(item)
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
_NUMBER = r"(?:FA|LV|MV|DR|MC|TY|LN)-?[0-9]{3,10}(?:/[0-9]{1,10})?(?![A-Z0-9])"
_NUMBERS = rf"{_NUMBER}(?:(?:和|及|、|,|，){_NUMBER})*"
_EXCLUSION = re.compile(
    rf"{_REMOVE}(?:批号(?:为)?)?({_NUMBERS})|({_NUMBERS})(?:这[一几]批)?{_REMOVE}"
)


def _excluded_batches(question: str) -> set[str]:
    text = "".join(question.upper().split())
    if (
        re.search(rf"(?:不要|不用|不必|别|不){_REMOVE}", text)
        or re.search(
            r"同期|对比|同比|环比|[年月周天]|[0-9]日|\d{4}-\d|换成|改查|改为|"
            r"[0-9][A-Z]罐?|异常|设备|日报|排产|漏报|检修|档案|飞书|照片",
            text,
        )
        or not re.search(
            r"上(?:一轮|次|面)|之前|刚才|这[一二两三四五六七八九十\d]*批|剩|"
            rf"其他条件不变|保持不变|^(?:请|那|再|先|帮我)*{_REMOVE}",
            text,
        )
    ):
        return set()
    return {
        batch
        for match in _EXCLUSION.finditer(text)
        for batch in re.findall(_NUMBER, match[1] or match[2])
    }


_EXTREME = re.compile(r"最高|最大|最低|最小")
_NEGATED = re.compile(rf"(?:不要|不用|不必|别|不){_REMOVE}")
_PREVIOUS = re.compile(
    r"(?:上面|上述|刚才|上一轮|上次|前面|剩下|剩余|这)(?:的)?(?:这)?"
    r"(?:[一二两三四五六七八九十\d]+|几|些|所有)?(?:批|组|段|记录)"
    r"|两个?(?:时段|日期段|区间)|本期和对比期|对比期和本期"
)
_NEW_FILTER = re.compile(
    r"同期|同比|环比|[年月周天]|\d+日|\d{4}-\d|换成|改查|改为|"
    r"恢复全部|不限|取消筛选|重新查|按罐|按日|按批号分组|[0-9][A-Z]罐?|"
    r"异常|设备|日报|排产|漏报|检修|档案|飞书|照片|手工|计划|进罐|实绩表"
)


def _trim_request(text: str) -> set[str]:
    if _NEGATED.search(text):
        return set()
    # “去掉 FA… 后最高是多少” asks for a statistic, not another exclusion.
    terms: list[str] = []
    for clause in re.findall(rf"{_REMOVE}([^，,。？?！!；;后剩]*)", text):
        matches = _EXTREME.findall(clause)
        if matches and re.search(
            r"(?:各|最高|最低|最大|最小|前|的)(?:[二两三四五六七八九十]|[2-9]|\d\d+)(?:批|个|条)",
            clause,
        ):
            raise HTTPException(422, "请明确要剔除的批号")
        terms.extend(matches)
    return {"high" if word in ("最高", "最大") else "low" for word in terms}


def _extreme_batches(rows: list[Row], sides: set[str]) -> set[str]:
    if not sides:
        return set()
    if len(rows) <= len(sides) or any(row.kg is None for row in rows):
        raise HTTPException(422, "可用批次数不足，请核对要排除的批号")
    amounts = [row.kg for row in rows if row.kg is not None]
    removed = set()
    for side in sides:
        value = max(amounts) if side == "high" else min(amounts)
        matches = [row.batch for row in rows if row.kg == value]
        if len(matches) != 1:
            raise HTTPException(422, "最高或最低产量有并列，请指定要排除的批号")
        removed.add(matches[0])
    return removed


def _subset(
    previous: InquiryPlan,
    tables: list[InquiryTable],
    removed: set[str],
    sides: set[str],
    *,
    from_previous: bool,
    expected: int | None = None,
) -> tuple[InquiryPlan, list[InquiryTable]]:
    # Never compute from a truncated view, re-fill a top N or include dates in
    # the gap between comparison periods. A batch in both periods counts once.
    by_batch: dict[str, Row] = {}
    for table in tables:
        if len(table.rows) != table.stats.count:
            raise HTTPException(422, "明细未完整展示，请先缩小查询范围")
        for row in table.rows:
            if not row.batch or (row.batch in by_batch and by_batch[row.batch] != row):
                raise HTTPException(422, "批号缺失或对应多个值，请先核对台账")
            by_batch[row.batch] = row
    if expected is not None and expected != len(by_batch):
        raise HTTPException(422, "所指批次数与上一轮不一致，请确认范围或指定批号")
    if not removed.issubset(by_batch):
        raise HTTPException(422, "要排除的批号不在上轮结果中，请核对批号")
    remaining = [r for b, r in by_batch.items() if b not in removed]
    if sides:
        removed = removed | _extreme_batches(remaining, sides)
        remaining = [r for r in remaining if r.batch not in removed]
    scoped = previous.model_copy(deep=True)
    if scoped.compare:
        scoped.start = scoped.end = scoped.compare = None
    scoped.latest = None
    scoped.batches = [r.batch for r in remaining] if len(remaining) <= 30 else []
    result = summarize("output", remaining, scoped, scoped, False)
    origin = "上一轮" if from_previous else "本次筛选的"
    result.stats.label = "、".join(dict.fromkeys(t.stats.label for t in tables))
    selection = "合并去重" if previous.compare else "统计"
    if removed:
        selection = "排除 " + ", ".join(sorted(removed))
    result.note = f"按{origin} {len(by_batch)} 批的快照{selection}。" + result.note
    return scoped, [result]


def exclude_previous(
    previous: InquiryAnswer, question: str
) -> tuple[InquiryPlan, list[InquiryTable]] | None:
    """Use only complete authorized snapshots for relative output questions."""
    if (
        previous.plan.datasets != ["output"]
        or not previous.tables
        or any(t.source != "output" for t in previous.tables)
    ):
        return None
    text = "".join(question.upper().split())
    positive = re.sub(
        r"(?:不要|不用|不按|别)(?:用|拿|按)?(?:排产|计划)(?:的)?罐号(?:替代|代替)?",
        "",
        text,
    )
    if (
        _NEW_FILTER.search(positive)
        or re.search(r"最近|最新", positive)
        or _NEGATED.search(text)
    ):
        return None
    removed = _excluded_batches(positive)
    sides = _trim_request(text)
    if not removed and not sides:
        if not _PREVIOUS.search(positive) or re.search(_NUMBER, positive):
            return None
        if re.search(
            r"排名|前\d|后\d|只看|仅看|只查|只要|大于|小于|超过|低于|高于|对比期单独",
            positive,
        ):
            return None
        # Keep an existing comparison for ordinary period-specific questions.
        if previous.plan.compare and not re.search(
            r"两段|两组|两个|这.{0,3}批|本期和对比期|对比期和本期", positive
        ):
            return None
    scope = re.split(_REMOVE, text, maxsplit=1)[0]
    count = re.search(r"(?:这|那|上面|刚才)([0-9]{1,4})批", scope)
    subset = _subset(
        previous.plan,
        previous.tables,
        removed,
        sides,
        from_previous=True,
        expected=int(count[1]) if count else None,
    )
    rest = re.search(r"剩(?:下|余)?(?:的)?(?:这)?([0-9]{1,4})批", text)
    if rest and int(rest[1]) != subset[1][0].stats.count:
        raise HTTPException(422, "剩余批次数与核算结果不一致，请确认范围或指定批号")
    return subset


async def query(
    db: AsyncSession,
    auth: insights.Access,
    plan: InquiryPlan,
    now: datetime,
    *,
    question: str = "",
) -> list[InquiryTable]:
    if getattr(auth, "scope", FA).stage == "extraction":
        from app.modules.production.insight_extraction import (
            DETAIL,
            Periods,
            extraction_tables,
            read_ledgers,
            read_periods,
        )

        data = await read_ledgers(db, auth.scope, plan.datasets)
        await _history(db, auth, plan, data.rows)
        needs_calendar = plan.calendar != "natural" and any(
            data.rows[key] for key in ("finished", *DETAIL)
        )
        periods = (
            await read_periods(db, auth.scope)
            if needs_calendar
            else Periods(auth.scope.product, [])
        )
        return extraction_tables(data, periods, plan, now.date())
    rows: dict[Dataset, list[Row]] = defaultdict(list)
    if set(plan.datasets) & {
        "output",
        "schedule",
        "missing",
        "equipment",
        "fa450",
        "statin",
    }:
        await _production(db, auth, plan, now, rows)
    if set(plan.datasets) & {"receipts", "inbound", "flow"}:
        from app.modules.production.insight_sources import other_rows

        rows.update(await other_rows(db, auth.scope, plan.datasets))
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
    if plan.datasets == ["output"]:
        sides = _trim_request("".join(question.split()))
        if sides:
            if plan.compare or plan.order != "recent":
                raise HTTPException(422, "请先查出要比较的批次，再指定排除范围")
            narrowed, tables = _subset(plan, tables, set(), sides, from_previous=False)
            plan.latest = None
            plan.batches = narrowed.batches
    return tables
