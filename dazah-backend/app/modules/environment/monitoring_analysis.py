"""Rule hits first. The model only explains a hit and cannot decide who is notified."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime
from statistics import median

from app.modules.environment.monitoring_factors import flag_label
from app.modules.environment.monitoring_standards import DISCHARGE_LIMITS, breach_text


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
    latest = points[-1]
    baseline = _earlier_median(points)
    if latest.flag and latest.flag != "N":
        return _hit(
            station_mn,
            station_name,
            factor_code,
            factor_name,
            "anomaly",
            latest,
            f"{station_name}的{factor_name}标记不是正常",
            baseline,
        )
    outside = breach_text(
        factor_code,
        latest.value,
        station_name=station_name,
        factor_name=factor_name,
    )
    if outside:
        return _hit(
            station_mn,
            station_name,
            factor_code,
            factor_name,
            "anomaly",
            latest,
            outside,
            baseline,
        )
    if _period_is_rising(
        [item.value for item in points], ratio=ratio, trend_points=trend_points
    ):
        recent = points[-trend_points:]
        rising_baseline = median(item.value for item in points[:-trend_points])
        return _hit(
            station_mn,
            station_name,
            factor_code,
            factor_name,
            "rising",
            latest,
            (
                f"{station_name}的{factor_name}近期整体上升，"
                f"由{_fmt(rising_baseline)}升至{_fmt(recent[-1].value)}"
            ),
            rising_baseline,
        )
    earlier = [item.value for item in points[:-1]]
    if earlier and latest.value > median(earlier) * ratio:
        level = median(earlier)
        return _hit(
            station_mn,
            station_name,
            factor_code,
            factor_name,
            "anomaly",
            latest,
            (
                f"{station_name}的{factor_name}为{_fmt(latest.value)}，"
                f"高于近期水平{_fmt(level)}"
            ),
            level,
        )
    return None


@dataclass(frozen=True)
class ChartSample:
    time: str
    value: float
    flag: str


def _period_is_rising(values: list[float], *, ratio: float, trend_points: int) -> bool:
    """A short climb is ordinary noise.

    The recent window must clear the earlier level.
    """
    if trend_points < 2 or len(values) < trend_points + 1:
        return False
    earlier = values[:-trend_points]
    recent = values[-trend_points:]
    if not earlier or not all(
        recent[index] < recent[index + 1] for index in range(len(recent) - 1)
    ):
        return False
    baseline = median(earlier)
    return baseline > 0 and recent[-1] > baseline * ratio


def scan_chart_findings(
    series: dict[str, list[ChartSample]],
    *,
    names: dict[str, str],
    ratio: float,
    trend_points: int,
    station_name: str,
) -> list[dict[str, str]]:
    """One trend conclusion per factor, plus real status marks and isolated spikes."""
    findings: list[dict[str, str]] = []
    for code, points in series.items():
        factor_name = names.get(code, code)
        for point in points:
            if _normal(point):
                continue
            label = flag_label(point.flag)
            findings.append(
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
        breaches = [
            (point, text)
            for point in points
            if _normal(point)
            and (
                text := breach_text(
                    code,
                    point.value,
                    station_name=station_name,
                    factor_name=factor_name,
                )
            )
        ]
        if breaches:
            limit = DISCHARGE_LIMITS[code]
            last, last_text = breaches[-1]
            summary = (
                last_text
                if len(breaches) == 1
                else (
                    f"{station_name}的{factor_name}有{len(breaches)}个点超出标准{limit.text}，"
                    f"最近一次{last.time}为{_fmt(last.value)}"
                )
            )
            for index, (point, text) in enumerate(breaches):
                findings.append(
                    _chart_finding(
                        point.time,
                        code,
                        factor_name,
                        "anomaly",
                        "超标",
                        summary if index == len(breaches) - 1 else text,
                        listed=index == len(breaches) - 1,
                    )
                )
            continue
        trend_time = _append_trend(
            findings,
            points,
            code=code,
            factor_name=factor_name,
            ratio=ratio,
            trend_points=trend_points,
            station_name=station_name,
        )
        if trend_time is not None:
            continue
        for offset, point in enumerate(points):
            if _normal(point) and _local_spike(points, offset, ratio):
                findings.append(
                    _chart_finding(
                        point.time,
                        code,
                        factor_name,
                        "anomaly",
                        "偏离",
                        f"{station_name}的{factor_name}在{point.time}明显高于这段历史",
                    )
                )
    findings.sort(key=lambda item: (item["time"], item["factor"]))
    return findings


def _append_trend(
    findings: list[dict[str, str]],
    points: list[ChartSample],
    *,
    code: str,
    factor_name: str,
    ratio: float,
    trend_points: int,
    station_name: str,
) -> str | None:
    normal = [point for point in points if _normal(point)]
    if not _period_is_rising(
        [point.value for point in normal], ratio=ratio, trend_points=trend_points
    ):
        return None
    start = normal[0]
    end = normal[-1]
    findings.append(
        _chart_finding(
            end.time,
            code,
            factor_name,
            "rising",
            "上升",
            (
                f"{station_name}的{factor_name}这段历史整体上升，"
                f"由{_fmt(start.value)}升至{_fmt(end.value)}"
            ),
        )
    )
    return end.time


def _local_spike(points: list[ChartSample], offset: int, ratio: float) -> bool:
    point = points[offset]
    others = [
        item.value
        for index, item in enumerate(points)
        if index != offset and _normal(item)
    ]
    if len(others) < 3:
        return False
    baseline = median(others)
    if baseline <= 0 or point.value <= baseline * ratio:
        return False
    if (
        offset > 0
        and _normal(points[offset - 1])
        and point.value <= points[offset - 1].value
    ):
        return False
    if (
        offset + 1 < len(points)
        and _normal(points[offset + 1])
        and point.value < points[offset + 1].value
    ):
        return False
    return True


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


def _earlier_median(points: list[SeriesPoint]) -> float | None:
    earlier = [item.value for item in points[:-1]]
    if not earlier:
        return None
    return float(median(earlier))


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
