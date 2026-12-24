"""Read-only, product-scoped extraction plans and inbound ledgers."""

import calendar
import math
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production import fermentation_board_service as board
from app.modules.production.inquiry_schemas import (
    Dataset,
    InquiryPeriod,
    InquiryPlan,
    InquiryTable,
)
from app.modules.production.inquiry_schemas import InquiryRow as Row
from app.modules.production.insight_schemas import ExtractionOverview, Signal
from app.modules.production.insight_scope import Scope
from app.modules.production.insight_signals import BEIJING
from app.modules.production.models import ProductionPlan
from app.modules.production.schedule_excel_models import ScheduleExcelArchive
from app.modules.warehouse import public_api as warehouse

PLAN: tuple[Dataset, ...] = ("extract_plan", "reported")
DETAIL: tuple[Dataset, ...] = ("confirmed", "unconfirmed")
BOOKS: tuple[Dataset, ...] = (*PLAN, "finished", *DETAIL)


def extraction_datasets(scope: Scope) -> list[Dataset]:
    if scope.stage != "extraction":
        return []
    keys: list[Dataset] = [*BOOKS, "experience"]
    if scope.page:
        keys.insert(0, "receipts")
    return keys


def in_area(scope: Scope, site: str, *, plan: bool = False) -> bool:
    """Exact aliases only. 203 and 203-3 are different areas."""
    value = re.sub(r"\s+", "", unicodedata.normalize("NFKC", site)).lower()
    if not value:
        return scope.page is None and not plan
    if "发酵" in value or "菌种" in value:
        return False
    # The DR workshop page uses the historical route 201-3 for 201二车间（DR）.
    if value in {"201二车间(dr)", "201-2车间(dr)", "201-2-dr", "201-2-dr车间"}:
        return scope.product == "DR"
    if value in {"201二车间(mc)", "201-2车间(mc)", "201-2-mc", "201-2-mc车间"}:
        return scope.product == "MC"
    value = re.sub(r"(?:提炼)?车间$", "", value)
    for cn, digit in enumerate("一二三四", 1):
        value = value.replace(digit, f"-{cn}")
    if scope.page is None:
        # Only a product/stage aggregate is available; never return a site name.
        return bool(re.fullmatch(r"20[123](?:-\d+)?", value)) or site.strip() in {
            "提炼",
            "提炼车间",
            "提炼工段",
        }
    if scope.product in {"MC", "DR"}:
        return value == "201-2"
    return value == scope.workshop


def last_day(day: date) -> date:
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


@dataclass
class Periods:
    product: str
    archives: list[list[list[Any]]]
    cache: dict[date, tuple[date, date]] = field(default_factory=dict)

    def bounds(self, day: date) -> tuple[date, date]:
        anchor = day.replace(day=15)
        if anchor not in self.cache:
            self.cache[anchor] = board.unified_accounting_period(anchor)
            for rows in self.archives:
                period = board.current_period(
                    rows, datetime.combine(anchor, time(12)), self.product
                )
                if period and period[0] <= anchor <= period[1]:
                    self.cache[anchor] = period
                    break
        return self.cache[anchor]

    def month(self, day: date) -> date:
        start, end = self.bounds(day)
        if start <= day <= end:
            return day.replace(day=1)
        neighbour = (
            day.replace(day=1) - timedelta(days=1)
            if day < start
            else last_day(day) + timedelta(days=1)
        )
        return neighbour.replace(day=1)

    def interval(self, period: InquiryPeriod, natural: bool) -> InquiryPeriod:
        if natural:
            return period
        start, end = period.start, period.end
        return InquiryPeriod(
            start=self.bounds(start)[0] if start and start.day == 1 else start,
            end=self.bounds(end)[1] if end and end == last_day(end) else end,
        )


def align_extraction(
    plan: InquiryPlan, question: str, previous: InquiryPlan | None, today: date
) -> None:
    """Preserve the requested window across changes of ledger, before conversion."""
    for window in (plan, plan.compare):
        if window and any(
            day and not 1900 <= day.year <= 9998 for day in (window.start, window.end)
        ):
            raise HTTPException(422, "请核对查询日期")
    text = "".join(question.split())
    follow = re.search(
        r"^(再|那|这些|其中|还有|只看|同样|改成|按|换成)|呢[？?]?$|继续|上轮|之前|条件不变|对应",
        text,
    )
    has_time = re.search(
        r"不限|最近|最新|全部历史|所有历史|\d+[年月日]|[上本下今去当]个?[年月周天]|昨天|过去|近\d|\d{4}[-/]\d",
        text,
    )
    if previous and follow and not has_time:
        if plan.start is None and plan.end is None:
            plan.start, plan.end = previous.start, previous.end
            if not plan.compare and not re.search("只看本期|只看当期", text):
                plan.compare = previous.compare
        if (
            not plan.batches
            and previous.batches
            and not re.search("全部|所有|不限批号", text)
            and set(plan.datasets) <= set(DETAIL)
        ):
            plan.batches = previous.batches
        if plan.calendar is None:
            plan.calendar = previous.calendar
    if re.search(
        r"自然[月日年]|\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}月\d{1,2}[日号]", text
    ):
        plan.calendar = "natural"
    elif re.search("扎账|扎帐|结账|结帐", text):
        plan.calendar = "accounting"
    if (
        re.search("本月|这个月|本期", text)
        and not plan.compare
        and not re.search(r"最近|上月|上个月|\d+[日号]|至今|截至", text)
        and set(plan.datasets).intersection(BOOKS)
    ):
        anchor = (
            today
            if plan.calendar == "natural"
            else board.unified_accounting_period(today)[1]
        )
        plan.start, plan.end = anchor.replace(day=1), last_day(anchor)
    if plan.calendar is None:
        partial = (plan.start and plan.start.day != 1) or (
            plan.end and plan.end != last_day(plan.end)
        )
        plan.calendar = "natural" if partial or plan.group == "day" else "accounting"
    if not set(plan.datasets).intersection({"experience", "receipts"}):
        if (
            re.search("未确认|待确认|还没确认|尚未确认|没有确认|没确认", text)
            and "已确认" not in text
        ):
            plan.datasets = ["unconfirmed"]
        elif re.search("完成率|缺口|距离计划|还差|完成进度|未完成计划", text):
            if plan.latest or plan.tanks or plan.batches or plan.order != "recent":
                raise HTTPException(
                    422, "请按时间范围查询完整计划和入库量，再查看批次明细"
                )
            plan.datasets = (
                ["extract_plan", "reported", "finished"]
                if "reported" in plan.datasets
                or re.search("填报完成|实际完成|计划表完成", text)
                else ["extract_plan", "finished"]
            )
        elif re.search(
            "入库批次|入库批号|入库明细|入库的批次", text
        ) and plan.datasets == ["finished"]:
            plan.datasets = ["confirmed"]
    if re.search("按月|每月|各月", text) or (
        plan.group == "batch" and set(plan.datasets).issubset({*PLAN, "finished"})
    ):
        plan.group = "month"
    if "finished" in plan.datasets and set(plan.datasets).intersection(PLAN):
        if plan.latest:
            raise HTTPException(422, "请选择完整时间范围对照提炼计划和入库总账")
        if plan.group not in {"month", "year"}:
            plan.group = "month"
    if set(plan.datasets).intersection({*PLAN, "finished"}) and (
        plan.tanks or plan.batches
    ):
        raise HTTPException(422, "总账和提炼计划按产品汇总，查询成品批号请使用入库明细")
    if plan.stage or (
        (plan.tanks or plan.group == "tank") and plan.datasets != ["receipts"]
    ):
        raise HTTPException(422, "该筛选条件不适用于当前提炼数据")


async def read_periods(db: AsyncSession, scope: Scope) -> Periods:
    # Same bounded archive search as the overview. Only retain period boundaries
    # in the calculations sent to the client; no schedule content is disclosed.
    rows = await db.scalars(
        select(ScheduleExcelArchive.rows)
        .where(
            ScheduleExcelArchive.product_code == scope.product,
            ScheduleExcelArchive.is_deleted.is_(False),
        )
        .order_by(ScheduleExcelArchive.created_at.desc())
        .limit(24)
    )
    return Periods(scope.product, list(rows))


@dataclass
class Ledgers:
    rows: dict[Dataset, list[Row]] = field(default_factory=lambda: defaultdict(list))
    notes: dict[Dataset, str] = field(default_factory=dict)
    synced: dict[Dataset, datetime] = field(default_factory=dict)


async def read_plans(db: AsyncSession, scope: Scope, data: Ledgers) -> None:
    plan = ProductionPlan
    result = await db.execute(
        select(
            plan.plan_date,
            plan.workshop,
            plan.unit,
            plan.planned_yield,
            plan.actual_completion,
        ).where(
            plan.product_name == scope.name,
            plan.is_deleted.is_(False),
            plan.plan_date.is_not(None),
        )
    )
    for day, site, unit, planned, reported in result:
        if (
            not day
            or not in_area(scope, site or "", plan=True)
            or str(unit).strip().lower() not in {"kg", "千克", "公斤"}
        ):
            continue
        pairs: tuple[tuple[Dataset, float | None, str], ...] = (
            ("extract_plan", planned, "提炼计划"),
            ("reported", reported, "计划表实际完成"),
        )
        for key, qty, kind in pairs:
            if qty is not None and math.isfinite(qty) and qty >= 0:
                data.rows[key].append(Row(day=day, kg=qty, kind=kind))


async def read_book(
    db: AsyncSession, scope: Scope, data: Ledgers, detail: bool
) -> None:
    postings, stamp = await warehouse.finished_postings(
        db, product_name=scope.name, detail=detail
    )
    keys: tuple[Dataset, ...] = DETAIL if detail else ("finished",)
    if stamp is None:
        for key in keys:
            data.notes[key] = (
                "成品入库明细尚未同步" if detail else "成品入库总账尚未同步"
            )
        return
    for key in keys:
        data.synced[key] = stamp.astimezone(BEIJING)
    for row in postings:
        if row.stage and row.stage not in {
            "提炼",
            "提炼工段",
            "提炼车间",
            "成品",
            "成品入库",
        }:
            continue
        if not all(in_area(scope, site) for site in row.sites or ("",)):
            continue
        if not row.day or not (1900 <= row.day.year <= 9998) or row.quantity is None:
            for key in keys:
                data.notes[key] = (
                    "存在缺少有效日期或重量的记录，已排除，合计仅含可核对记录"
                )
            continue
        if detail:
            if row.confirmed is None or not valid_label(scope, row.batch):
                for key in keys:
                    data.notes[key] = "存在批号或确认状态无法核对的记录，已排除"
                continue
            target: Dataset = "confirmed" if row.confirmed else "unconfirmed"
            kind = "已确认入库" if row.confirmed else "待确认入库"
        else:
            target = "finished"
            kind = "入库总账"
        data.rows[target].append(
            Row(day=row.day, batch=row.batch, kg=float(row.quantity), kind=kind)
        )


def valid_label(scope: Scope, value: str) -> bool:
    return bool(
        scope.batch.fullmatch(value)
        or re.fullmatch(r"[0-9]{3,16}", value)
        or re.fullmatch(rf"{scope.product}(?:-[A-Z0-9]{{1,10}}){{1,4}}", value)
    )


async def read_ledgers(db: AsyncSession, scope: Scope, keys: list[Dataset]) -> Ledgers:
    if (
        not set(keys).issubset(extraction_datasets(scope))
        or scope.stage != "extraction"
    ):
        raise HTTPException(403, "无权查询所选来源")
    data = Ledgers()
    if "receipts" in keys:
        from app.modules.production.insight_sources import _receipts

        data.rows["receipts"] = await _receipts(db, scope)
    if set(keys).intersection(PLAN):
        await read_plans(db, scope, data)
    if "finished" in keys:
        await read_book(db, scope, data, False)
    if set(keys).intersection(DETAIL):
        await read_book(db, scope, data, True)
    return data


def total(rows: list[Row]) -> float | None:
    values = [Decimal(str(r.kg)) for r in rows if r.kg is not None]
    return float(sum(values)) if values else None


def rates(
    planned: float | None, inbound: float | None
) -> tuple[float | None, float | None]:
    if not planned or planned < 0 or inbound is None:
        return None, None
    p, q = Decimal(str(planned)), Decimal(str(inbound))
    return float(round(q * 100 / p, 2)), float(round(max(p - q, Decimal(0)), 2))


def period_rows(rows: list[Row], start: date, end: date) -> list[Row]:
    return [r for r in rows if r.day and start <= r.day <= end]


def extraction_tables(
    data: Ledgers, periods: Periods, plan: InquiryPlan, today: date
) -> list[InquiryTable]:
    from app.modules.production.inquiry_data import summarize

    tables = []
    natural = plan.calendar == "natural"
    coverage: dict[tuple[bool, Dataset], set[date]] = {}
    for source in plan.datasets:
        entries = data.rows[source]
        is_book = source == "finished" or source in DETAIL
        if is_book:
            entries = [r for r in entries if r.day and r.day <= today]
        months = (
            {r.day: periods.month(r.day) for r in entries if r.day}
            if is_book and not natural
            else None
        )
        for comparison, interval in ((False, plan), (True, plan.compare)):
            if interval is None:
                continue
            actual = periods.interval(interval, natural) if is_book else interval
            table = summarize(source, entries, plan, actual, comparison, periods=months)
            if source in PLAN or source == "finished":
                coverage[comparison, source] = {
                    months[r.day] if months else r.day.replace(day=1)
                    for r in entries
                    if r.day
                    and (not actual.start or r.day >= actual.start)
                    and (not actual.end or r.day <= actual.end)
                }
            if is_book:
                table.note += (
                    "按自然日筛选。"
                    if natural
                    else "按扎账周期统计，明细保留实际入库日。"
                )
                if stamp := data.synced.get(source):
                    table.note += f"最近同步 {stamp:%Y-%m-%d %H:%M}（北京时间）。"
            if note := data.notes.get(source):
                table.note += note + "。"
            tables.append(table)
    for table in tables:
        key = (table.comparison, "finished")
        if table.source in PLAN and key in coverage:
            booked = coverage[table.comparison, "finished"]
            planned = coverage[table.comparison, table.source]
            if booked and planned and booked != planned:
                table.note += INCOMPLETE
    return tables


INCOMPLETE = "与入库总账覆盖月份不一致，不计算跨月合计完成率或差额。"


def completion_lines(tables: list[InquiryTable]) -> list[str]:
    result = []
    for comparison in (False, True):
        selected = {t.source: t for t in tables if t.comparison == comparison}
        planned = selected.get("extract_plan")
        finished = selected.get("finished")
        reported = selected.get("reported")
        if not finished or not (planned or reported):
            continue
        prefix = "对比期" if comparison else "本期"
        if any("已排除" in t.note for t in selected.values()):
            result.append(f"{prefix}含无法核对的记录，暂不计算完成率和差额。")
            continue
        if planned:
            rate, gap = rates(
                planned.stats.total,
                finished.stats.total if INCOMPLETE not in planned.note else None,
            )
            if rate is not None and gap is not None:
                result.append(
                    f"{prefix}入库完成率 {rate:.2f}%，计划缺口 {gap:,.2f} kg。"
                )
            else:
                result.append(f"{prefix}缺少有效计划或入库总账，无法计算完成率。")
            if len(planned.groups) > 1:
                totals = {g.label: g.total for g in finished.groups}
                for item in planned.groups:
                    pct, missing = rates(item.total, totals.get(item.label))
                    if pct is not None and missing is not None:
                        result.append(
                            f"{item.label} 完成率 {pct:.2f}%，缺口 {missing:,.2f} kg。"
                        )
                    else:
                        result.append(f"{item.label} 缺少可比数据。")
        if (
            reported
            and INCOMPLETE not in reported.note
            and reported.stats.total is not None
            and finished.stats.total is not None
        ):
            delta = Decimal(str(reported.stats.total)) - Decimal(
                str(finished.stats.total)
            )
            result.append(f"{prefix}计划表实际完成量减入库总账 {delta:,.2f} kg。")
    return result


async def overview(
    db: AsyncSession, scope: Scope, today: date
) -> tuple[list[Signal], ExtractionOverview, int]:
    data = await read_ledgers(db, scope, extraction_datasets(scope))
    periods = await read_periods(db, scope)
    month = periods.month(today)
    start, end = periods.bounds(month)
    if not start <= today <= end:
        start, end = board.unified_accounting_period(today)
        month = end.replace(day=1)
    cutoff = today - timedelta(days=89)
    signals = []
    receipts = data.rows["receipts"]
    for r in receipts:
        if r.day is None or (
            cutoff <= r.day <= today and r.kg is not None and r.kg <= 0
        ):
            signals.append(
                Signal(
                    kind="数据核对",
                    day=r.day or today,
                    target=r.batch,
                    title="核对接收日期或数量",
                    evidence=[
                        f"{r.batch} 接收日期 {r.day or '缺失'}，台账产品量"
                        f"{str(r.kg) + ' kg' if r.kg is not None else '未记录'}。"
                    ],
                )
            )
    count = sum(1 for r in receipts if r.day and cutoff <= r.day <= today)
    plans = period_rows(data.rows["extract_plan"], month, last_day(month))
    planned = total(plans)
    reported = total(period_rows(data.rows["reported"], month, last_day(month)))
    finished = data.rows["finished"]
    latest = max((r.day for r in finished if r.day and r.day <= today), default=None)
    inbound = total(period_rows(finished, start, today))
    pending = period_rows(data.rows["unconfirmed"], start, today)
    rate, gap = rates(planned, inbound if "finished" not in data.notes else None)
    notes = list(dict.fromkeys(data.notes.values()))
    if not planned:
        notes.append("本期暂无有效提炼计划（kg）")
    if "finished" in data.synced and inbound is None:
        notes.append("本期暂无可归属的入库总账记录")
    if scope.page and not receipts:
        notes.append("暂无接收台账")
    if scope.page:
        notes.append("仅统计匹配当前车间的计划和仓储记录")
    info = ExtractionOverview(
        start=start,
        end=end,
        planned=planned,
        reported=reported,
        inbound=inbound,
        completion=rate,
        gap=gap,
        pending=len(pending)
        if "unconfirmed" in data.synced and ("unconfirmed" not in data.notes or pending)
        else None,
        last_inbound=latest,
        ledger_synced=data.synced.get("finished"),
        detail_synced=data.synced.get("confirmed"),
        notices=notes,
    )
    month_key = month.strftime("%Y-%m")

    def check(title: str, evidence: str) -> None:
        signals.append(
            Signal(
                kind="数据核对",
                target=month_key,
                day=start,
                title=title,
                evidence=[f"统计周期 {start} 至 {end}。", evidence],
            )
        )

    for r in period_rows(data.rows["unconfirmed"], cutoff, today):
        signals.append(
            Signal(
                kind="数据核对",
                target=r.batch,
                day=r.day or today,
                title="成品入库待确认",
                evidence=[
                    f"{r.day} 入库明细登记 {r.kg} kg，尚未确认，不计入已确认明细。"
                ],
            )
        )
    duplicates = Counter(
        (r.batch, r.day, r.kg)
        for r in period_rows(data.rows["confirmed"], cutoff, today)
    )
    for (batch, day, kg), n in duplicates.items():
        if n > 1:
            signals.append(
                Signal(
                    kind="数据核对",
                    target=batch,
                    day=day or today,
                    title="核对相同入库明细",
                    evidence=[
                        f"同一批号在 {day} 有 {n} 笔已确认记录，每笔 {kg} kg。"
                        "可能为分次入库，未自动删除。"
                    ],
                )
            )
    if (
        reported is not None
        and inbound is not None
        and "finished" not in data.notes
        and abs(reported - inbound) >= 0.01
    ):
        check(
            "计划表与仓储入库量有差异",
            f"计划表填报 {reported:,.2f} kg，入库总账 {inbound:,.2f} kg，"
            "请核对记账日期和来源。",
        )
    halted = (await board.get_line_halted_map(db)).get(scope.product, False)
    if not halted and rate is not None and gap and planned:
        elapsed = (today - start).days * 100 / ((end - start).days + 1)
        if rate < elapsed:
            check(
                "入库进度低于已过时间比例",
                f"计划 {planned:,.2f} kg，入库完成 {rate:.2f}%，缺口 {gap:,.2f} kg。"
                "按日历进度对照，分批入库需人工核对。",
            )
    return signals, info, count
