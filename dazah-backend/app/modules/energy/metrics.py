"""Plant electricity facts, as-of forecasts and out-of-sample comparisons."""

from calendar import monthrange
from datetime import date
from decimal import Decimal
from math import isfinite
from typing import Literal

from fastapi import HTTPException
from pydantic import Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.energy.ledger_fields import normalize_label, workbook_field_label
from app.modules.energy.ledger_schemas import WorkbookReport
from app.modules.energy.ledger_service import EnergyLedgerService
from app.modules.energy.ledger_source_policy import DAILY_USAGE_SHEET, canonical_sheet
from app.modules.energy.ledger_workbook import (
    EnergyWorkbookService,
    MonthlyWorkbookSummary,
)
from app.modules.energy.models import EnergyMetric
from app.platform.identity.models import User
from app.shared.metric_history import (
    MetricHistory,
    MetricReport,
    MetricRow,
    MetricScope,
    Observation,
    PeriodQuery,
    Quality,
    fingerprint,
    last,
    report,
    shift,
    today,
)

PAGE = "energy:reports"
SOURCE = "日用量第6列"
DEFINITIONS = {
    "用电量": "日用量第6列有效日期之和，缺日仅为小计",
    "日均用电量": "用电小计÷有效天数",
    "环比(%)": "与上月相同口径完整月比较，分母为零不计算",
}
FORECAST = {
    "预测用电量": "最近三个连续完整已结束月合计÷三月天数×下月天数，统计估算",
    "回测MAE": "最多回看24个月，按相同预测时点取最近三个可验证月的平均绝对误差",
    "回测MAPE(%)": "实际非零样本平均绝对百分比误差",
    "绝对误差": "原预测与完整月实际用电量差的绝对值",
    "绝对百分比误差(%)": "绝对误差÷实际值×100，实际为零不计算",
}


class ForecastQuery(PeriodQuery):
    mode: Literal["next", "versions", "errors"] = Field(
        "next",
        description="next 预测下月，versions 查询历史预测，errors 查询预测与实际的偏差",
    )
    months: int = Field(6, ge=1, le=24)

    @model_validator(mode="after")
    def check_mode(self) -> "ForecastQuery":
        if self.mode == "next" and (self.end_month or self.page != 1):
            raise ValueError("新预测仅支持下月，不指定截止月份或翻页")
        return self


def electricity_history(db: AsyncSession, user: User | None) -> MetricHistory:
    return MetricHistory(
        db, EnergyMetric, MetricScope.granted(user, PAGE, "not_applicable")
    )


def electricity(book: WorkbookReport, as_of: date) -> tuple[Observation, str]:
    month = date(book.year, book.month, 1)
    through = min(last(month), as_of)
    expected = {month.replace(day=d) for d in range(1, through.day + 1)}
    columns = [c for c in book.columns if c.key == "6"]
    column = columns[0] if len(columns) == 1 else None
    unit = column.unit.strip() if column else ""
    label = (
        normalize_label(workbook_field_label(column.label).split("·")[-1])
        if column
        else ""
    )
    identity_ok = bool(
        column
        and canonical_sheet(book.dataset) == canonical_sheet(DAILY_USAGE_SHEET)
        and column.value_kind == "usage"
        and column.quantity_kind in ("electricity", "")
        and label
        in {
            "电日用量",
            "电量",
            "全厂电量",
            "日用电量",
            "全厂用电量",
            "用电量",
            "电日总量",
        }
    )
    issues = []
    if not identity_ok:
        issues.append("日用量第6列缺失或电量字段不匹配")
    if unit not in {"kWh", "kW·h", "千瓦时", "度", "MWh", "兆瓦时", "万千瓦时", "万度"}:
        issues.append("用电量单位未核实")
        unit = ""
    seen: set[date] = set()
    values: dict[date, Decimal] = {}
    raw = []
    for day in book.rows:
        if day.date not in expected:
            continue
        cell = day.cells.get("6")
        raw.append((day.date, cell.model_dump(mode="json") if cell else None))
        if day.date in seen:
            values.pop(day.date, None)
            if "日期重复" not in issues:
                issues.append("日期重复")
            continue
        seen.add(day.date)
        if (
            not cell
            or cell.status not in {"complete", "adjusted"}
            or cell.value is None
        ):
            continue
        if (
            not cell.value.is_finite()
            or not isfinite(float(cell.value))
            or cell.value < 0
        ):
            if "存在无效读数" not in issues:
                issues.append("存在无效读数")
            continue
        if identity_ok:
            values[day.date] = cell.value
    ongoing = month == shift(as_of, 0)
    missing = sorted(expected - values.keys())
    status: Quality = (
        "invalid"
        if issues
        else "no_data"
        if not values
        else "partial"
        if missing or ongoing
        else "complete"
    )
    if missing:
        issues.append(f"缺少{len(missing)}天有效记录")
    if ongoing:
        issues.append("本月未结束")
    subtotal = sum(values.values(), Decimal(0)) if values else None
    item = Observation(
        kind="electricity",
        source=f"{SOURCE}·{label}",
        month=month,
        through=through,
        unit=unit or None,
        status=status,
        valid=len(values),
        expected=len(expected),
        missing_dates=missing,
        issues=issues,
        values={
            "用电量": float(subtotal) if subtotal is not None else None,
            "日均用电量": float(subtotal / len(values))
            if subtotal is not None and unit
            else None,
            "环比(%)": None,
        },
    )
    return item, fingerprint([book.edit_version, raw])


def comparable(items: list[Observation]) -> bool:
    return bool(items) and all(
        r.status == "complete"
        and r.unit
        and r.unit == items[0].unit
        and r.source == items[0].source
        and r.version == items[0].version
        and r.values.get("用电量") is not None
        for r in items
    )


def estimate(inputs: list[Observation], target: date) -> float | None:
    if (
        len(inputs) != 3
        or [i.month for i in inputs] != [shift(target, n) for n in (-4, -3, -2)]
        or not comparable(inputs)
    ):
        return None
    total = sum((Decimal(str(i.values["用电量"])) for i in inputs), Decimal(0))
    return float(
        round(
            total
            * monthrange(target.year, target.month)[1]
            / sum(i.valid for i in inputs),
            4,
        )
    )


def prediction(months: list[MetricRow], target: date) -> Observation:
    inputs = months[-3:]
    value = estimate(list(inputs), target)
    issues = []
    if value is None:
        for item in inputs:
            if item.status == "complete":
                continue
            reason = "、".join(item.issues) or "未取得完整数据"
            subtotal = item.values.get("用电量")
            if subtotal is not None:
                reason += f"，原表小计 {subtotal} {item.unit or '（单位未核实）'}"
            issues.append(f"{item.month:%Y-%m} {reason}")
        if not issues:
            issues = ["连续三个月的电量字段或计量单位不一致"]
    errors: list[float] = []
    percentages = []
    # Each backtest leaves out the month in progress at that historical origin.
    for index in range(len(months) - 1, 3, -1):
        if len(errors) == 3:
            break
        actual = months[index]
        window = months[index - 4 : index - 1]
        predicted = estimate(list(window), actual.month)
        amount = actual.values["用电量"]
        if (
            predicted is None
            or amount is None
            or not comparable([*window, actual, *inputs])
        ):
            continue
        error = abs(predicted - amount)
        errors.append(error)
        if amount:
            percentages.append(error * 100 / amount)
    return Observation(
        kind="forecast",
        month=target,
        through=last(inputs[-1].month),
        source=inputs[-1].source,
        version="daily-mean-v1",
        unit=inputs[-1].unit if value is not None else None,
        expected=3,
        valid=sum(i.status == "complete" for i in inputs),
        status="complete" if value is not None else "unavailable",
        issues=issues,
        basis=[r.revision for r in months],
        values={
            "预测用电量": value,
            "回测样本数": len(errors),
            "百分比误差样本数": len(percentages),
            "回测MAE": round(sum(errors) / len(errors), 4) if errors else None,
            "回测MAPE(%)": round(sum(percentages) / len(percentages), 4)
            if percentages
            else None,
        },
    )


class ElectricityAnalysis:
    def __init__(self, db: AsyncSession, user: User | None):
        self.history = electricity_history(db, user)
        self.workbook = EnergyWorkbookService(EnergyLedgerService(db, user))

    async def load(self, month: date, as_of: date) -> tuple[Observation, str]:
        try:
            book = await self.workbook.report(
                month.year, month.month, DAILY_USAGE_SHEET
            )
        except HTTPException as exc:
            if exc.status_code not in (404, 502, 503, 504):
                raise
            return Observation(
                kind="electricity",
                source=SOURCE,
                month=month,
                through=min(as_of, last(month)),
                expected=min(as_of, last(month)).day,
                valid=0,
                status="unavailable",
                issues=["未能取得当月电量报表"],
                values={"用电量": None},
            ), "unavailable"
        return electricity(book, as_of)

    async def record_report(self, summary: MonthlyWorkbookSummary) -> None:
        """Reconcile previously issued forecasts when the ordinary report is read."""
        start = date(summary.year, summary.month, 1)
        if (
            start <= today()
            and canonical_sheet(summary.dataset) == canonical_sheet(DAILY_USAGE_SHEET)
            and any(column.key == "6" for column in summary.columns)
        ):
            await self.sequence(start, 1)

    async def reconcile(self, actual: MetricRow) -> None:
        if actual.status != "complete":
            return
        amount = actual.values["用电量"]
        if amount is None:
            return
        q = PeriodQuery(end_month=actual.month, months=1, page_size=24)
        while True:
            versions, total = await self.history.read("forecast", q)
            for original in versions:
                predicted = original.values.get("预测用电量")
                if (
                    predicted is None
                    or original.unit != actual.unit
                    or original.source != actual.source
                ):
                    continue
                error = abs(amount - predicted)
                item = Observation(
                    kind="error",
                    month=actual.month,
                    through=actual.through,
                    unit=actual.unit,
                    source=actual.source,
                    expected=1,
                    valid=1,
                    status="complete",
                    basis=[original.revision, actual.revision],
                    values={
                        "预测用电量": predicted,
                        "实际用电量": amount,
                        "绝对误差": round(error, 4),
                        "绝对百分比误差(%)": round(error * 100 / amount, 4)
                        if amount
                        else None,
                    },
                )
                await self.history.save(item, item.basis)
            if q.page * q.page_size >= total:
                break
            q.page += 1

    async def sequence(self, start: date, count: int) -> list[MetricRow]:
        as_of = today()
        previous, previous_digest = await self.load(shift(start, -1), as_of)
        rows = []
        for n in range(count):
            item, digest = await self.load(shift(start, n), as_of)
            prior = previous.values["用电量"]
            amount = item.values["用电量"]
            if comparable([previous, item]) and prior and amount is not None:
                item.values["环比(%)"] = round((amount / prior - 1) * 100, 4)
            elif previous.status == item.status == "complete" and not comparable(
                [previous, item]
            ):
                item.issues.append("与上月单位或来源不一致，环比不可用")
            saved = await self.history.save(item, [digest, previous_digest])
            rows.append(saved)
            await self.reconcile(saved)
            previous, previous_digest = item, digest
        return rows

    async def trend(self, q: PeriodQuery) -> MetricReport:
        if q.history:
            rows, total = await self.history.read("electricity", q)
        else:
            offset = (q.page - 1) * q.page_size
            total = q.months
            rows = (
                await self.sequence(
                    shift(q.start, offset), min(total - offset, q.page_size)
                )
                if offset < total
                else []
            )
        return report(q, DEFINITIONS, rows, total)

    async def forecast(self, q: ForecastQuery) -> MetricReport:
        if q.mode != "next" or q.history:
            history = q.model_copy(update={"history": True})
            kind: Literal["error", "forecast"] = (
                "error" if q.mode == "errors" else "forecast"
            )
            rows, total = await self.history.read(
                kind, history, include_next=kind == "forecast" and not q.end_month
            )
            return report(history, FORECAST, rows, total)
        target = shift(today(), 1)
        months = await self.sequence(shift(target, -8), 7)
        result = prediction(months, target)
        # Extend only if a gap prevented a backtest, bounded like a trend query.
        while (
            result.status == "complete"
            and result.values["回测样本数"] != 3
            and len(months) < 24
        ):
            count = min(4, 24 - len(months))
            older = await self.sequence(shift(months[0].month, -count), count)
            months = older + months
            result = prediction(months, target)
        saved = await self.history.save(result, result.basis)
        return report(q, FORECAST, [saved], 1)
