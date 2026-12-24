"""History for the line chart and the filterable table."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.environment.models import (
    EnvironmentFeishuSettings,
    MonitoringStation,
)
from app.modules.environment.monitoring_analysis import (
    ChartSample,
    TrendFit,
    explain_chart_findings,
    scan_chart_findings,
)
from app.modules.environment.monitoring_factors import flag_label
from app.modules.environment.monitoring_schemas import (
    MonitoringReadingsOut,
    ReadingRowOut,
)
from app.modules.environment.monitoring_store import (
    format_local_time,
    local_readings,
    parse_platform_time,
    save_readings,
)
from app.modules.environment.monitoring_sync import upstream_service

SHANGHAI = ZoneInfo("Asia/Shanghai")
Period = Literal["day", "week", "month", "quarter"]
_WINDOWS: dict[Period, tuple[Literal["hour", "day", "realtime"], int]] = {
    "day": ("hour", 1),
    "week": ("day", 7),
    "month": ("day", 31),
    "quarter": ("day", 92),
}


async def load_trend(
    session: AsyncSession,
    *,
    mn: str,
    period: Period,
    explain: bool = False,
) -> dict[str, object]:
    granularity, days = _WINDOWS[period]
    anchor = await _anchor(session, mn)
    end = anchor
    begin = end - timedelta(days=days)
    current = await _ensure(session, mn, granularity, begin, end)
    if period == "day" and len({row.data_time for row in current.rows}) < 2:
        day_start = anchor.replace(hour=0, minute=0, second=0, microsecond=0)
        current = await _ensure(session, mn, "realtime", day_start, anchor, limit=3000)
        granularity = "realtime"
    points = []
    grouped: dict[str, list[ChartSample]] = defaultdict(list)
    names = {column.code: column.name for column in current.columns}
    units = {column.code: column.unit for column in current.columns}
    for row in reversed(current.rows):
        for code, item in row.values.items():
            if item.value is None:
                continue
            points.append(
                {
                    "time": row.data_time,
                    "factor": names.get(code, code),
                    "code": code,
                    "unit": units.get(code, ""),
                    "value": item.value,
                    "flag_label": item.flag_label or flag_label(item.flag),
                }
            )
            grouped[code].append(
                ChartSample(row.data_time, float(item.value), item.flag or "N")
            )
    settings = (
        (
            await session.execute(
                select(EnvironmentFeishuSettings).where(
                    EnvironmentFeishuSettings.is_deleted.is_(False)
                )
            )
        )
        .scalars()
        .first()
    )
    station = (
        await session.execute(
            select(MonitoringStation).where(
                MonitoringStation.mn == mn,
                MonitoringStation.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    station_id = getattr(station, "id", None) if station is not None else None
    fits = (
        await _history_fits(session, station_id, granularity)
        if station_id is not None
        else None
    )
    findings = scan_chart_findings(
        grouped,
        names=names,
        ratio=float(settings.anomaly_ratio) if settings is not None else 1.5,
        trend_points=settings.trend_points if settings is not None else 3,
        station_name=station.name if station is not None and station.name else mn,
        history=grouped,
        fits=fits,
    )
    if explain:
        findings = await explain_chart_findings(findings, mn)
    return {
        "period": period,
        "begin": format_local_time(begin),
        "end": format_local_time(end),
        "points": points,
        "findings": findings,
    }


_FIT_SQL = text(
    """
    WITH normal AS (
        SELECT factor_code,
               EXTRACT(EPOCH FROM data_time) AS x,
               value::float AS y
        FROM environment.monitoring_readings
        WHERE station_id = :station_id
          AND granularity = :granularity
          AND is_deleted = false
          AND value IS NOT NULL
          AND (flag = 'N' OR flag = '')
    ),
    stats AS (
        SELECT factor_code,
               regr_slope(y, x) AS slope,
               regr_intercept(y, x) AS intercept,
               avg(y) AS mean_y,
               regr_count(y, x) AS n
        FROM normal
        GROUP BY factor_code
    )
    SELECT stats.factor_code,
           COALESCE(stats.slope, 0) AS slope,
           COALESCE(stats.intercept, stats.mean_y) AS intercept,
           sqrt(avg(power(
               normal.y - (
                   COALESCE(stats.intercept, stats.mean_y)
                   + COALESCE(stats.slope, 0) * normal.x
               ),
               2
           ))) AS sigma
    FROM stats
    JOIN normal ON normal.factor_code = stats.factor_code
    WHERE stats.n >= 3
    GROUP BY stats.factor_code, stats.slope, stats.intercept, stats.mean_y
    """
)


async def _history_fits(
    session: AsyncSession, station_id: object, granularity: str
) -> dict[str, TrendFit]:
    rows = (
        await session.execute(
            _FIT_SQL,
            {"station_id": station_id, "granularity": granularity},
        )
    ).all()
    fits: dict[str, TrendFit] = {}
    for row in rows:
        fits[str(row.factor_code)] = TrendFit(
            float(row.slope),
            float(row.intercept),
            float(row.sigma or 0),
        )
    return fits


async def _anchor(session: AsyncSession, mn: str) -> datetime:
    station = (
        await session.execute(
            select(MonitoringStation).where(
                MonitoringStation.mn == mn,
                MonitoringStation.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    latest = station.latest_data_time if station is not None else None
    now = datetime.now(SHANGHAI)
    if latest is None:
        return now
    if latest.tzinfo is None:
        latest = latest.replace(tzinfo=SHANGHAI)
    else:
        latest = latest.astimezone(SHANGHAI)
    return latest if latest < now - timedelta(hours=6) else now


def _covers(rows: list[ReadingRowOut], begin: datetime, granularity: str) -> bool:
    times = []
    for row in rows:
        try:
            times.append(parse_platform_time(row.data_time))
        except ValueError:
            continue
    if len(set(times)) < 2:
        return False
    earliest = min(times)
    slack = timedelta(days=1) if granularity == "day" else timedelta(hours=3)
    return earliest <= begin + slack


async def _ensure(
    session: AsyncSession,
    mn: str,
    granularity: Literal["realtime", "minute", "hour", "day"],
    begin: datetime,
    end: datetime,
    limit: int | None = None,
) -> MonitoringReadingsOut:
    begin_text = begin.strftime("%Y-%m-%d %H:%M:%S")
    end_text = end.strftime("%Y-%m-%d %H:%M:%S")
    current = await local_readings(
        session,
        mn=mn,
        granularity=granularity,
        begin=begin_text,
        end=end_text,
        limit=limit,
    )
    if _covers(current.rows, begin, granularity):
        return current
    try:
        fetched = await (await upstream_service(session)).readings(
            mn=mn, granularity=granularity, begin=begin_text, end=end_text
        )
        if fetched.rows:
            await save_readings(session, fetched, station_name=fetched.station_name)
            await session.commit()
            current = await local_readings(
                session,
                mn=mn,
                granularity=granularity,
                begin=begin_text,
                end=end_text,
                limit=limit,
            )
    except Exception:
        return current
    return current
