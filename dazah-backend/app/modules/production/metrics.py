"""Comparable monthly plan observations, isolated from operational plan writes."""

from datetime import date
from math import isfinite
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import (
    Date,
    Select,
    String,
    and_,
    cast,
    func,
    literal,
    null,
    or_,
    select,
)
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production.models import ProductionMetric, ProductionPlan
from app.modules.production.repository import ProductionRepository
from app.platform.identity.models import User
from app.shared.metric_history import (
    MetricHistory,
    MetricReport,
    MetricScope,
    Observation,
    PeriodQuery,
    last,
    report,
    shift,
    today,
)

PAGE = "production:plan:sales-plan"
DEFINITIONS = {
    "计划产量": "按月、车间及单位汇总已填计划量，可按产品拆分",
    "实际产量": "相同分组已填实际完成量",
    "完成率(%)": "填报完整且计划量大于零时，实际合计÷计划合计×100",
    "填报完整率(%)": "计划量及实际量均已填的记录数÷计划记录数×100",
    "环比(百分点)": "本期完成率减上期完成率，未结束月份对齐相同天数",
    "缺实际量(条)": "实际量为空的记录数",
}


class PlanQuery(PeriodQuery):
    workshop: str | None = Field(None, min_length=1, max_length=64)
    product_name: str | None = Field(None, min_length=1, max_length=128)
    by_product: bool = Field(False, description="按产品分别统计，默认车间和单位汇总")


class MissingPlanQuery(PeriodQuery):
    workshop: str | None = Field(None, min_length=1, max_length=64)
    product_name: str | None = Field(None, min_length=1, max_length=128)
    history: Literal[False] = False


class MissingRow(BaseModel):
    id: UUID
    workshop: str | None
    product_name: str
    plan_date: date
    unit: str | None


class MissingPage(BaseModel):
    items: list[MissingRow]
    total: int
    page: int
    page_size: int


class Aggregate(BaseModel):
    month: date
    workshop: str | None
    product: str | None
    unit: str | None
    n: int
    filled: int
    actual_count: int
    planned: float | None
    actual: float | None
    minimum: float | None
    revision: str

    @property
    def invalid(self) -> bool:
        return (
            not self.unit
            or self.unit in {"待确认", "未知", "-"}
            or any(
                v is not None and (not isfinite(v) or v < 0)
                for v in (self.actual, self.planned, self.minimum)
            )
        )

    @property
    def rate(self) -> float | None:
        if (
            self.invalid
            or self.n != self.filled
            or not self.planned
            or self.actual is None
        ):
            return None
        value = self.actual / self.planned * 100
        return value if isfinite(value) else None


def observation(item: Aggregate, prior: Aggregate | None, as_of: date) -> Observation:
    issues = []
    if item.invalid:
        issues.append("单位未核实或产量异常")
    if item.filled < item.n:
        issues.append("存在未填报记录，仅显示已填小计")
    if item.planned == 0:
        issues.append("计划合计为零，完成率不可计算")
    through = min(last(item.month), as_of)
    ongoing = item.month == shift(as_of, 0)
    if ongoing:
        issues.append("本月未结束，仅统计截至当日")
        if through.day > last(shift(item.month, -1)).day:
            prior = None
            issues.append("上月无相同截止日，暂不计算环比")
    rate = item.rate
    change = (
        rate - prior.rate
        if rate is not None and prior and prior.rate is not None
        else None
    )
    return Observation(
        kind="plan",
        month=item.month,
        through=through,
        source="生产计划台账",
        unit=item.unit,
        workshop=item.workshop,
        product=item.product,
        status="invalid"
        if item.invalid or item.planned == 0
        else "partial"
        if issues
        else "complete",
        expected=item.n,
        valid=item.filled,
        issues=issues,
        values={
            "计划产量": None if item.invalid else item.planned,
            "实际产量": None if item.invalid else item.actual,
            "完成率(%)": round(rate, 4) if rate is not None else None,
            "填报完整率(%)": round(100 * item.filled / item.n, 4),
            "环比(百分点)": round(change, 4) if change is not None else None,
            "缺实际量(条)": item.n - item.actual_count,
        },
    )


def plan_history(db: AsyncSession, user: User | None) -> MetricHistory:
    return MetricHistory(db, ProductionMetric, MetricScope.granted(user, PAGE, "all"))


class PlanAnalysis:
    def __init__(self, db: AsyncSession, user: User | None):
        self.db = db
        self.history = plan_history(db, user)

    async def missing(self, q: MissingPlanQuery) -> MissingPage:
        p = ProductionPlan
        stmt = select(p).where(
            *ProductionRepository._plan_conditions(
                q.product_name, q.workshop, q.start, min(last(q.end), today())
            ),
            p.actual_completion.is_(None),
        )
        total = await self.db.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = await self.db.scalars(
            stmt.order_by(p.plan_date, p.id)
            .offset((q.page - 1) * q.page_size)
            .limit(q.page_size)
        )
        return MissingPage(
            items=[MissingRow.model_validate(r, from_attributes=True) for r in rows],
            total=total or 0,
            page=q.page,
            page_size=q.page_size,
        )

    async def trend(self, q: PlanQuery) -> MetricReport:
        if q.history:
            saved, total = await self.history.read(
                "plan",
                q,
                workshop=q.workshop,
                product=q.product_name,
                split_product=q.by_product or bool(q.product_name),
            )
            return report(q, DEFINITIONS, saved, total)

        as_of = today()
        p = ProductionPlan
        month = cast(func.date_trunc("month", p.plan_date), Date)
        unit = func.nullif(func.btrim(p.unit), "")
        product = (
            p.product_name if q.by_product or q.product_name else cast(null(), String)
        )

        # Filter before grouping, paginate only the final monthly groups.
        def groups(start: date, end: date) -> Select[tuple[object, ...]]:
            return (
                select(
                    month.label("month"),
                    p.workshop,
                    unit.label("unit"),
                    product.label("product"),
                    func.count().label("n"),
                    func.count()
                    .filter(
                        and_(
                            p.planned_yield.is_not(None),
                            p.actual_completion.is_not(None),
                        )
                    )
                    .label("filled"),
                    func.count(p.actual_completion).label("actual_count"),
                    func.sum(p.planned_yield).label("planned"),
                    func.sum(p.actual_completion).label("actual"),
                    func.min(func.least(p.planned_yield, p.actual_completion)).label(
                        "minimum"
                    ),
                    func.md5(
                        func.string_agg(
                            func.concat(
                                p.id,
                                ":",
                                p.updated_at,
                                ":",
                                p.planned_yield,
                                ":",
                                p.actual_completion,
                            ),
                            aggregate_order_by(literal(","), p.id),
                        )
                    ).label("revision"),
                )
                .where(
                    *ProductionRepository._plan_conditions(
                        q.product_name, q.workshop, start, end
                    )
                )
                .group_by(month, p.workshop, unit, product)
            )

        current = groups(q.start, min(as_of, last(q.end))).cte("current_groups")
        total = await self.db.scalar(select(func.count()).select_from(current)) or 0
        selected = (
            select(current)
            .order_by(
                current.c.workshop, current.c.product, current.c.unit, current.c.month
            )
            .offset((q.page - 1) * q.page_size)
            .limit(q.page_size)
        )
        items = [
            Aggregate.model_validate(row)
            for row in (await self.db.execute(selected)).mappings()
        ]
        rows = []
        if not total and q.page == 1:
            empty = Observation(
                kind="plan",
                source="生产计划台账",
                month=q.end,
                through=min(as_of, last(q.end)),
                workshop=q.workshop,
                product=q.product_name,
                status="no_data",
                expected=0,
                valid=0,
                issues=[f"{q.start} 至 {min(as_of, last(q.end))} 无匹配计划"],
                values={},
            )
            rows.append(await self.history.save(empty, q.start))
            return report(q, DEFINITIONS, rows, 1)
        if not items:
            return report(q, DEFINITIONS, [], total)
        prev_end = last(shift(q.end, -1))
        partial = q.end == shift(as_of, 0)
        # The previous month is also needed in full for its own row. This query
        # only supplies comparison denominators, never shortens a full report.
        if partial:
            prev_end = prev_end.replace(day=min(as_of.day, prev_end.day))
        comparisons = groups(shift(q.start, -1), prev_end).where(
            or_(
                *(
                    and_(
                        month == shift(item.month, -1),
                        p.workshop == item.workshop,
                        unit == item.unit,
                        product == item.product,
                    )
                    for item in items
                )
            )
        )
        previous = (await self.db.execute(comparisons)).mappings()
        lookup = {
            (
                r["month"],
                r["workshop"],
                r["product"],
                r["unit"],
            ): Aggregate.model_validate(r)
            for r in previous
        }
        for item in items:
            prior = lookup.get(
                (shift(item.month, -1), item.workshop, item.product, item.unit)
            )
            rows.append(
                await self.history.save(
                    observation(item, prior, as_of),
                    [item.revision, prior.revision if prior else None],
                )
            )
        return report(q, DEFINITIONS, rows, total)
