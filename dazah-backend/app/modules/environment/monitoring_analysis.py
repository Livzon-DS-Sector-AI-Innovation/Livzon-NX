"""Rule hits first. The model only explains a hit and cannot decide who is notified."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime
from math import sqrt
from zoneinfo import ZoneInfo

from app.modules.environment.monitoring_factors import flag_label
from app.modules.environment.monitoring_standards import (
    DISCHARGE_LIMITS,
    DischargeLimit,
    breach_text,
)

SIGMA_MULTIPLIER = 6
SHANGHAI = ZoneInfo("Asia/Shanghai")
_FLAT_GAP = 1e-9


@dataclass(frozen=True)
class SeriesPoint:
    at: datetime
    value: float
    flag: str


@dataclass(frozen=True)
class RuleHit:
    station_mn: str
    station_name: str
    factor_code: str
    factor_name: str
    condition: str
    at: datetime
    rule_text: str
    value: float | None = None
    baseline: float | None = None
    flag: str = "N"


def evaluate_series(
    points: list[SeriesPoint],
    *,
    ratio: float,
    trend_points: int,
    station_mn: str,
    station_name: str,
    factor_code: str,
    factor_name: str,
) -> RuleHit | None:
    if not points:
        return None
    del ratio, trend_points
    return evaluate_point(
        points,
        points[-1],
        station_mn=station_mn,
        station_name=station_name,
        factor_code=factor_code,
        factor_name=factor_name,
    )


def evaluate_point(
    points: list[SeriesPoint],
    target: SeriesPoint,
    *,
    station_mn: str,
    station_name: str,
    factor_code: str,
    factor_name: str,
) -> RuleHit | None:
    fitted = fit_trend(
        [
            (item.at, item.value)
            for item in points
            if item.at != target.at and _series_normal(item)
        ]
    )
    trend = trend_value(fitted, target.at) if fitted is not None else None
    if target.flag and target.flag != "N":
        return _hit(
            station_mn,
            station_name,
            factor_code,
            factor_name,
            "anomaly",
            target,
            f"{station_name}的{factor_name}标记不是正常",
            trend,
        )
    reason = _trend_reason(
        factor_code,
        target.value,
        trend,
        fitted.sigma if fitted is not None else None,
        station_name=station_name,
        factor_name=factor_name,
    )
    if reason:
        return _hit(
            station_mn,
            station_name,
            factor_code,
            factor_name,
            "anomaly",
            target,
            reason,
            trend,
        )
    return None


@dataclass(frozen=True)
class ChartSample:
    time: str
    value: float
    flag: str


def scan_chart_findings(
    series: dict[str, list[ChartSample]],
    *,
    names: dict[str, str],
    ratio: float,
    trend_points: int,
    station_name: str,
    history: dict[str, list[ChartSample]] | None = None,
    fits: dict[str, TrendFit] | None = None,
) -> list[dict[str, str]]:
    """Mark points outside the all-history trend band, or outside the standard."""
    del ratio, trend_points
    findings: list[dict[str, str]] = []
    source = history or series
    for code, points in series.items():
        factor_name = names.get(code, code)
        history_points = source.get(code, points)
        factor_findings: list[dict[str, str]] = []
        for point in points:
            if not _normal(point):
                label = flag_label(point.flag)
                factor_findings.append(
                    _chart_finding(
                        point.time,
                        code,
                        factor_name,
                        "anomaly",
                        label or "异常",
                        (
                            f"{station_name}的{factor_name}在{point.time}"
                            f"标记为{label or point.flag}"
                        ),
                    )
                )
                continue
            fitted = None if fits is None else fits.get(code)
            if fits is None:
                fitted = fit_trend(
                    [
                        (_parse_time(item.time), item.value)
                        for item in history_points
                        if _normal(item) and item.time != point.time
                    ]
                )
            trend = (
                trend_value(fitted, _parse_time(point.time))
                if fitted is not None
                else None
            )
            reason = _trend_reason(
                code,
                point.value,
                trend,
                fitted.sigma if fitted is not None else None,
                station_name=station_name,
                factor_name=factor_name,
            )
            if reason:
                standard = breach_text(
                    code,
                    point.value,
                    station_name=station_name,
                    factor_name=factor_name,
                )
                factor_findings.append(
                    _chart_finding(
                        point.time,
                        code,
                        factor_name,
                        "anomaly",
                        "超标" if standard else "偏离",
                        reason,
                    )
                )
        _collapse_breaches(factor_findings, station_name, factor_name, code)
        findings.extend(factor_findings)
    findings.sort(key=lambda item: (item["time"], item["factor"]))
    return findings


def _fmt(value: float) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".")


async def explain_chart_findings(
    findings: list[dict[str, str]],
    station_mn: str,
) -> list[dict[str, str]]:
    """Replace rule text only when the model repeats that same time and factor."""
    if not findings:
        return findings
    chosen = findings[-12:]
    payload = [
        {"time": item["time"], "code": item["code"], "rule": item["text"]}
        for item in chosen
    ]
    try:
        from app.core.llm import llm_client

        raw = await llm_client.chat_json(
            [
                {
                    "role": "user",
                    "content": (
                        "这些监测命中已经由规则确定，不要改变判定，也不要新增命中。"
                        f"station_mn={station_mn}。"
                        "为每条写一句中文说明。"
                        '只返回 JSON：{"items":[{"time":"","code":"","summary":""}]}。'
                        f"命中：{json.dumps(payload, ensure_ascii=False)}"
                    ),
                }
            ],
            expected_keys=["items"],
            config_type="text",
            timeout=20,
        )
    except Exception:
        return findings
    items = raw.get("items")
    if not isinstance(items, list):
        return findings
    summaries: dict[tuple[str, str], str] = {}
    allowed = {(item["time"], item["code"]) for item in chosen}
    for item in items:
        if not isinstance(item, dict):
            continue
        key = (str(item.get("time") or ""), str(item.get("code") or ""))
        summary = item.get("summary")
        if key in allowed and isinstance(summary, str) and summary.strip():
            summaries[key] = summary.strip()
    return [
        {**item, "text": summaries.get((item["time"], item["code"]), item["text"])}
        for item in findings
    ]


def notification_key(hit: RuleHit, day: date) -> tuple[str, str, str, date]:
    return (hit.station_mn, hit.factor_code, hit.condition, day)


async def notify_hits(
    hits: list[RuleHit],
    recipients: dict[str, list[str]],
    already: set[tuple[str, str, str, date]],
    day: date,
    sender: Callable[[str, str], Awaitable[None]],
    explainer: Callable[[RuleHit], Awaitable[str]],
) -> list[dict[str, object]]:
    """One attempt per hit per day. A failed send is recorded and not retried."""
    results: list[dict[str, object]] = []
    for hit in hits:
        key = notification_key(hit, day)
        if key in already:
            continue
        text = await explainer(hit)
        people = recipients.get(hit.station_mn, [])
        if not people:
            already.add(key)
            continue
        for open_id in people:
            try:
                await sender(open_id, text)
                success = True
                detail = text[:500]
            except Exception:
                success = False
                detail = "飞书消息发送失败"
            results.append(
                {
                    "station_mn": hit.station_mn,
                    "factor_code": hit.factor_code,
                    "condition": hit.condition,
                    "notify_day": day,
                    "success": success,
                    "detail": detail,
                    "data_time": hit.at,
                }
            )
        already.add(key)
    return results


async def explain_hit(hit: RuleHit) -> str:
    """Model text is used only when it names the same station and factor."""
    try:
        from app.core.llm import llm_client

        raw = await llm_client.chat_json(
            [
                {
                    "role": "user",
                    "content": (
                        "只用 JSON 说明这次监测命中。"
                        f"station_mn={hit.station_mn} factor_code={hit.factor_code}。"
                        f"规则结论：{hit.rule_text}"
                    ),
                }
            ],
            expected_keys=["station_mn", "factor_code", "summary"],
            config_type="text",
        )
    except Exception:
        return hit.rule_text
    if (
        raw.get("station_mn") != hit.station_mn
        or raw.get("factor_code") != hit.factor_code
    ):
        return hit.rule_text
    summary = raw.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        return hit.rule_text
    return summary.strip()


@dataclass(frozen=True)
class TrendFit:
    slope: float
    intercept: float
    sigma: float


def fit_trend(samples: list[tuple[datetime, float]]) -> TrendFit | None:
    if len(samples) < 3:
        return None
    xs = [_epoch(at) for at, _value in samples]
    ys = [value for _at, value in samples]
    count = len(xs)
    mean_x = sum(xs) / count
    mean_y = sum(ys) / count
    variance = sum((x - mean_x) ** 2 for x in xs)
    if variance == 0:
        slope = 0.0
        intercept = mean_y
    else:
        slope = (
            sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True))
            / variance
        )
        intercept = mean_y - slope * mean_x
    residuals = [y - (intercept + slope * x) for x, y in zip(xs, ys, strict=True)]
    sigma = sqrt(sum(item * item for item in residuals) / count)
    return TrendFit(slope, intercept, sigma)


def trend_value(fit: TrendFit, at: datetime) -> float:
    return fit.intercept + fit.slope * _epoch(at)


def _trend_reason(
    code: str,
    value: float,
    trend: float | None,
    sigma: float | None,
    *,
    station_name: str,
    factor_name: str,
) -> str | None:
    limit = DISCHARGE_LIMITS.get(code)
    if limit is not None and trend is not None and _trend_beyond_standard(limit, trend):
        return breach_text(
            code, value, station_name=station_name, factor_name=factor_name
        )
    outside = breach_text(
        code, value, station_name=station_name, factor_name=factor_name
    )
    if outside:
        return outside
    if trend is None or sigma is None:
        return None
    gap = abs(value - trend)
    limit_gap = SIGMA_MULTIPLIER * sigma
    if sigma <= _FLAT_GAP:
        if gap <= _FLAT_GAP:
            return None
    elif gap <= limit_gap:
        return None
    return (
        f"{station_name}的{factor_name}为{_fmt(value)}，"
        f"趋势线为{_fmt(trend)}，超出正负{SIGMA_MULTIPLIER}倍标准差"
    )


def _trend_beyond_standard(limit: DischargeLimit, trend: float) -> bool:
    if limit.high is not None and trend > limit.high:
        return True
    return limit.low is not None and trend < limit.low


def _collapse_breaches(
    findings: list[dict[str, str]],
    station_name: str,
    factor_name: str,
    code: str,
) -> None:
    breaches = [item for item in findings if item["label"] == "超标"]
    if len(breaches) < 2:
        return
    limit = DISCHARGE_LIMITS.get(code)
    standard = limit.text if limit is not None else ""
    last = breaches[-1]
    for item in breaches[:-1]:
        item["listed"] = "0"
    last["text"] = (
        f"{station_name}的{factor_name}有{len(breaches)}个点超出标准{standard}，"
        f"最近一次{last['time']}"
    )


def _parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace(" ", "T"))
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=SHANGHAI)
    return parsed


def _epoch(at: datetime) -> float:
    if at.tzinfo is None:
        at = at.replace(tzinfo=SHANGHAI)
    return at.timestamp()


def _series_normal(point: SeriesPoint) -> bool:
    return not point.flag or point.flag == "N"


def _normal(point: ChartSample) -> bool:
    return not point.flag or point.flag == "N"


def _chart_finding(
    time: str,
    code: str,
    factor: str,
    condition: str,
    label: str,
    text: str,
    *,
    listed: bool = True,
) -> dict[str, str]:
    return {
        "time": time,
        "code": code,
        "factor": factor,
        "condition": condition,
        "label": label,
        "text": text,
        "listed": "1" if listed else "0",
    }


def _hit(
    station_mn: str,
    station_name: str,
    factor_code: str,
    factor_name: str,
    condition: str,
    latest: SeriesPoint,
    rule_text: str,
    baseline: float | None,
) -> RuleHit:
    return RuleHit(
        station_mn,
        station_name,
        factor_code,
        factor_name,
        condition,
        latest.at,
        rule_text,
        latest.value,
        baseline,
        latest.flag or "N",
    )
