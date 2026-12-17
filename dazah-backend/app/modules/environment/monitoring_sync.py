"""Scheduled pulls into environment-owned monitoring tables.

A failed pull records the reason and leaves the previous readings in place.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import async_session_factory
from app.core.exceptions import AppException
from app.modules.environment.models import EnvironmentFeishuSettings
from app.modules.environment.monitoring_client import MonitoringClient
from app.modules.environment.monitoring_schemas import (
    MonitoringReadingsOut,
    MonitoringStationOut,
)
from app.modules.environment.monitoring_service import MonitoringService
from app.modules.environment.monitoring_store import mark_sync_failure, save_readings
from app.platform.scheduler import ScheduleConfig, ScheduleStrategy, TaskDefinition

SHANGHAI = ZoneInfo("Asia/Shanghai")
_FAILURE = "污染源监控同步失败"
_PULL_LEASE = timedelta(minutes=20)


async def upstream_service(session: AsyncSession | None = None) -> MonitoringService:
    """连接信息优先读环保设置。设置页还没填时，才用部署环境变量。"""
    from app.modules.environment.settings_service import monitoring_connection

    if session is not None:
        saved = await monitoring_connection(session)
        if saved is not None:
            base_url, login_name, password_md5 = saved
            return MonitoringService(
                MonitoringClient(
                    base_url=base_url,
                    login_name=login_name,
                    password_md5=password_md5,
                )
            )
    settings = get_settings()
    return MonitoringService(
        MonitoringClient(
            base_url=settings.ENVIRONMENT_MONITORING_BASE_URL,
            login_name=settings.ENVIRONMENT_MONITORING_LOGIN,
            password_md5=settings.ENVIRONMENT_MONITORING_PASSWORD_MD5,
        )
    )


async def sync_realtime(session: AsyncSession, service: MonitoringService) -> None:
    await _sync_each(session, service, "realtime", *_rolling_window(days=30))


async def sync_previous_hour(session: AsyncSession, service: MonitoringService) -> None:
    end = datetime.now(SHANGHAI).replace(minute=0, second=0, microsecond=0)
    begin = end - timedelta(hours=1)
    await _sync_each(session, service, "hour", begin, end)


async def sync_yesterday(session: AsyncSession, service: MonitoringService) -> None:
    today = datetime.now(SHANGHAI).replace(hour=0, minute=0, second=0, microsecond=0)
    begin = today - timedelta(days=1)
    end = today - timedelta(seconds=1)
    await _sync_each(session, service, "day", begin, end)


async def backfill_minute_day(
    session: AsyncSession, service: MonitoringService, *, mn: str, day: str
) -> int:
    try:
        start = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=SHANGHAI)
    except ValueError as exc:
        raise AppException(status_code=422, message="日期格式应为 YYYY-MM-DD") from exc
    end = start.replace(hour=23, minute=59, second=59)
    readings = await service.readings(
        mn=mn,
        granularity="minute",
        begin=start.strftime("%Y-%m-%d %H:%M:%S"),
        end=end.strftime("%Y-%m-%d %H:%M:%S"),
    )
    await save_readings(session, readings, station_name=readings.station_name)
    return len(readings.rows)


async def _sync_each(
    session: AsyncSession,
    service: MonitoringService,
    granularity: str,
    begin: datetime,
    end: datetime,
) -> None:
    try:
        stations = await service.list_stations()
    except AppException as exc:
        await mark_sync_failure(session, exc.message)
        return
    except Exception:
        await mark_sync_failure(session, _FAILURE)
        return
    begin_text = begin.strftime("%Y-%m-%d %H:%M:%S")
    end_text = end.strftime("%Y-%m-%d %H:%M:%S")
    for station in stations:
        try:
            readings = await service.readings(
                mn=station.mn,
                granularity=granularity,  # type: ignore[arg-type]
                begin=None if granularity == "realtime" else begin_text,
                end=None if granularity == "realtime" else end_text,
            )
        except AppException as exc:
            await mark_sync_failure(session, exc.message)
            continue
        await save_readings(
            session,
            readings,
            station_name=station.name,
            pollute_type=station.pollute_type,
            pollute_type_name=station.pollute_type_name,
            oper_state=station.oper_state,
            oper_state_name=station.oper_state_name,
            update_latest=granularity == "realtime",
        )


def _rolling_window(*, days: int) -> tuple[datetime, datetime]:
    now = datetime.now(SHANGHAI)
    return now - timedelta(days=days), now + timedelta(days=1)


async def _run(
    sync: Callable[[AsyncSession, MonitoringService], Awaitable[None]],
) -> None:
    async with async_session_factory() as session:
        await sync(session, await upstream_service(session))
        await session.commit()


def history_pull_window(now: datetime) -> tuple[str, str, str]:
    """结束时间取到明天零点，跨度刚好不超过日 366 天、小时 31 天。"""
    end = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    pattern = "%Y-%m-%d %H:%M:%S"
    return (
        (end - timedelta(days=366)).strftime(pattern),
        (end - timedelta(days=31)).strftime(pattern),
        end.strftime(pattern),
    )


def pull_is_fresh(status: str, heartbeat: datetime | None, now: datetime) -> bool:
    if status != "running" or heartbeat is None:
        return False
    stamp = heartbeat if heartbeat.tzinfo is not None else heartbeat.replace(tzinfo=UTC)
    return now - stamp < _PULL_LEASE


async def read_history_pull(session: AsyncSession) -> dict[str, object]:
    row = await _pull_row(session, create=False)
    if row is None:
        return _pull_view()
    if row.pull_status == "running" and not pull_is_fresh(
        row.pull_status, row.pull_heartbeat_at, datetime.now(UTC)
    ):
        row.pull_status = "error"
        row.pull_error = "拉取已中断，请重新开始"
        row.pull_message = row.pull_error
        await session.commit()
    return _pull_view(row)


async def begin_history_pull(session: AsyncSession) -> dict[str, object]:
    row = await _pull_row(session, create=True)
    assert row is not None
    if pull_is_fresh(row.pull_status, row.pull_heartbeat_at, datetime.now(UTC)):
        raise AppException(status_code=409, message="监测数据正在拉取，请稍候")
    await _set_pull(
        session, status="running", done=0, total=0, message="正在连接监测平台"
    )
    return await read_history_pull(session)


async def run_history_pull() -> None:
    async with async_session_factory() as session:
        try:
            await pull_configured_history(session)
        except Exception as exc:
            await session.rollback()
            message = (
                exc.message if isinstance(exc, AppException) else "监测数据拉取失败"
            )
            await _set_pull(
                session, status="error", done=0, total=0, message=message, error=message
            )


async def pull_configured_history(session: AsyncSession) -> str:
    """用环保设置里的连接，把各站点能拿到的日均值和小时历史拉全。"""
    service = await upstream_service(session)
    day_begin, hour_begin, end = history_pull_window(datetime.now(SHANGHAI))
    stations = await service.list_stations()
    steps = ("日均值", "小时值", "最新值")
    total = len(stations) * len(steps)
    done = 0
    day_times = 0
    hour_times = 0
    await _set_pull(
        session,
        status="running",
        done=0,
        total=total,
        message="正在连接监测平台" if stations else "没有可拉取的站点",
    )
    for station in stations:
        day_rows = await _pull_step(
            session,
            service,
            station,
            "day",
            day_begin,
            end,
            done=done,
            total=total,
            label=steps[0],
        )
        await save_readings(
            session,
            day_rows,
            station_name=station.name,
            pollute_type=station.pollute_type,
            pollute_type_name=station.pollute_type_name,
            oper_state=station.oper_state,
            oper_state_name=station.oper_state_name,
        )
        day_times += len({row.data_time for row in day_rows.rows})
        done += 1
        await _set_pull(
            session,
            status="running",
            done=done,
            total=total,
            message=f"已完成{station.name}的{steps[0]}",
        )
        hour_rows = await _pull_step(
            session,
            service,
            station,
            "hour",
            hour_begin,
            end,
            done=done,
            total=total,
            label=steps[1],
        )
        await save_readings(
            session,
            hour_rows,
            station_name=station.name,
            pollute_type=station.pollute_type,
            pollute_type_name=station.pollute_type_name,
            oper_state=station.oper_state,
            oper_state_name=station.oper_state_name,
        )
        hour_times += len({row.data_time for row in hour_rows.rows})
        done += 1
        await _set_pull(
            session,
            status="running",
            done=done,
            total=total,
            message=f"已完成{station.name}的{steps[1]}",
        )
        latest = await _pull_step(
            session,
            service,
            station,
            "realtime",
            None,
            None,
            done=done,
            total=total,
            label=steps[2],
        )
        await save_readings(
            session,
            latest,
            station_name=station.name,
            pollute_type=station.pollute_type,
            pollute_type_name=station.pollute_type_name,
            oper_state=station.oper_state,
            oper_state_name=station.oper_state_name,
            update_latest=True,
        )
        done += 1
        await _set_pull(
            session,
            status="running",
            done=done,
            total=total,
            message=f"已完成{station.name}的{steps[2]}",
        )
    summary = (
        f"已拉取 {len(stations)} 个站点："
        f"日均值 {day_times} 天，小时值 {hour_times} 个时点"
    )
    await _set_pull(session, status="success", done=total, total=total, message=summary)
    return summary


async def _pull_step(
    session: AsyncSession,
    service: MonitoringService,
    station: MonitoringStationOut,
    granularity: Literal["realtime", "minute", "hour", "day"],
    begin: str | None,
    end: str | None,
    *,
    done: int,
    total: int,
    label: str,
) -> MonitoringReadingsOut:
    await _set_pull(
        session,
        status="running",
        done=done,
        total=total,
        message=f"正在拉取{station.name}的{label}",
    )
    return await service.readings(
        mn=station.mn, granularity=granularity, begin=begin, end=end
    )


async def _pull_row(
    session: AsyncSession, *, create: bool
) -> EnvironmentFeishuSettings | None:
    row = (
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
    if row is None and create:
        row = EnvironmentFeishuSettings()
        session.add(row)
        await session.flush()
    return row


async def _set_pull(
    session: AsyncSession,
    *,
    status: str,
    done: int,
    total: int,
    message: str,
    error: str = "",
) -> None:
    row = await _pull_row(session, create=True)
    assert row is not None
    row.pull_status = status
    row.pull_done = done
    row.pull_total = total
    row.pull_message = message[:200]
    row.pull_error = error[:200]
    row.pull_heartbeat_at = datetime.now(UTC)
    await session.commit()


def _pull_view(
    row: EnvironmentFeishuSettings | None = None,
) -> dict[str, object]:
    if row is None:
        return {"status": "idle", "done": 0, "total": 0, "message": "", "error": ""}
    return {
        "status": row.pull_status or "idle",
        "done": row.pull_done or 0,
        "total": row.pull_total or 0,
        "message": row.pull_message or "",
        "error": row.pull_error or "",
    }


async def run_realtime_sync() -> None:
    await _run(sync_realtime)


async def run_hourly_sync() -> None:
    await _run(sync_previous_hour)


async def run_daily_sync() -> None:
    await _run(sync_yesterday)


environment_realtime_sync_task = TaskDefinition(
    name="environment.monitoring_realtime",
    schedule=ScheduleConfig(interval_seconds=300),
    coro=run_realtime_sync,
    timeout_seconds=120,
    module="environment",
)
environment_hourly_sync_task = TaskDefinition(
    name="environment.monitoring_hour",
    schedule=ScheduleConfig(strategy=ScheduleStrategy.CRON, expression="5 * * * *"),
    coro=run_hourly_sync,
    timeout_seconds=180,
    module="environment",
)
environment_daily_sync_task = TaskDefinition(
    name="environment.monitoring_day",
    schedule=ScheduleConfig(strategy=ScheduleStrategy.CRON, expression="20 0 * * *"),
    coro=run_daily_sync,
    timeout_seconds=180,
    module="environment",
)
