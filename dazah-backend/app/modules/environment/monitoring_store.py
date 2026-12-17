"""Persist and read pollution-source readings owned by the environment module."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.environment.models import (
    MonitoringFactorDef,
    MonitoringReading,
    MonitoringStation,
)
from app.modules.environment.monitoring_factors import flag_label
from app.modules.environment.monitoring_schemas import (
    FactorColumnOut,
    MonitoringReadingsOut,
    MonitoringStationOut,
    ReadingRowOut,
    ReadingValueOut,
)
from app.modules.environment.monitoring_service import STATION_ORDER

SHANGHAI = ZoneInfo("Asia/Shanghai")
_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


def parse_platform_time(value: str) -> datetime:
    return datetime.strptime(value, _TIME_FORMAT).replace(tzinfo=SHANGHAI)


def format_local_time(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(SHANGHAI).strftime(_TIME_FORMAT)


async def list_local_stations(session: AsyncSession) -> list[MonitoringStationOut]:
    rows = (
        (
            await session.execute(
                select(MonitoringStation).where(MonitoringStation.is_deleted.is_(False))
            )
        )
        .scalars()
        .all()
    )
    rank = {mn: index for index, mn in enumerate(STATION_ORDER)}
    ordered = sorted(rows, key=lambda item: rank.get(item.mn, len(STATION_ORDER)))
    return [_station_out(item) for item in ordered]


async def local_readings(
    session: AsyncSession,
    *,
    mn: str,
    granularity: Literal["realtime", "minute", "hour", "day"],
    begin: str | None,
    end: str | None,
    limit: int | None = None,
) -> MonitoringReadingsOut:
    station = await _station_by_mn(session, mn)
    if station is None:
        from app.core.exceptions import AppException

        raise AppException(status_code=404, message="监测站点不存在")
    query = select(MonitoringReading).where(
        MonitoringReading.station_id == station.id,
        MonitoringReading.granularity == granularity,
        MonitoringReading.is_deleted.is_(False),
    )
    if begin and end:
        query = query.where(
            MonitoringReading.data_time >= parse_platform_time(begin),
            MonitoringReading.data_time <= parse_platform_time(end),
        )
    cap = limit if limit is not None else (20 if granularity == "realtime" else 5000)
    query = query.order_by(MonitoringReading.data_time.desc()).limit(cap)
    readings = (await session.execute(query)).scalars().all()
    factors = {
        item.code: item
        for item in (
            await session.execute(
                select(MonitoringFactorDef).where(
                    MonitoringFactorDef.is_deleted.is_(False)
                )
            )
        ).scalars()
    }
    columns: list[FactorColumnOut] = []
    seen: set[str] = set()
    grouped: dict[str, ReadingRowOut] = {}
    for reading in readings:
        code = reading.factor_code
        if code not in seen:
            seen.add(code)
            factor = factors.get(code)
            columns.append(
                FactorColumnOut(
                    code=code,
                    name=factor.name if factor is not None else code,
                    unit=factor.unit if factor is not None else "",
                )
            )
        stamp = format_local_time(reading.data_time) or ""
        row = grouped.get(stamp)
        if row is None:
            row = ReadingRowOut(data_time=stamp, values={})
            grouped[stamp] = row
        number = (
            float(reading.value)
            if isinstance(reading.value, int | float | Decimal)
            else None
        )
        row.values[code] = ReadingValueOut(
            value=number,
            flag=reading.flag,
            flag_label=flag_label(reading.flag),
        )
    return MonitoringReadingsOut(
        mn=station.mn,
        station_name=station.name,
        is_online=station.is_online,
        granularity=granularity,
        columns=columns,
        rows=list(grouped.values()),
        data_as_of=format_local_time(station.last_sync_at),
    )


async def save_readings(
    session: AsyncSession,
    payload: MonitoringReadingsOut,
    *,
    station_name: str,
    pollute_type: str = "",
    pollute_type_name: str = "",
    oper_state: int = 1,
    oper_state_name: str = "在运",
    update_latest: bool = False,
) -> None:
    now = datetime.now(SHANGHAI)
    fields: dict[str, object] = {
        "mn": payload.mn,
        "name": station_name or payload.station_name,
        "pollute_type": pollute_type,
        "pollute_type_name": pollute_type_name,
        "oper_state": oper_state,
        "oper_state_name": oper_state_name,
        "is_online": payload.is_online,
        "last_sync_at": now,
        "last_failure_reason": "",
    }
    if update_latest and payload.rows:
        fields["latest_data_time"] = parse_platform_time(payload.rows[0].data_time)
    station = await _upsert_station(session, **fields)
    for column in payload.columns:
        await session.execute(
            pg_insert(MonitoringFactorDef)
            .values(id=_new_id(), code=column.code, name=column.name, unit=column.unit)
            .on_conflict_do_update(
                index_elements=[MonitoringFactorDef.code],
                index_where=text("is_deleted = false"),
                set_={"name": column.name, "unit": column.unit},
            )
        )
    for row in payload.rows:
        stamp = parse_platform_time(row.data_time)
        for code, item in row.values.items():
            await session.execute(
                pg_insert(MonitoringReading)
                .values(
                    id=_new_id(),
                    station_id=station.id,
                    granularity=payload.granularity,
                    data_time=stamp,
                    factor_code=code,
                    value=item.value,
                    flag=item.flag,
                )
                .on_conflict_do_update(
                    index_elements=[
                        MonitoringReading.station_id,
                        MonitoringReading.granularity,
                        MonitoringReading.data_time,
                        MonitoringReading.factor_code,
                    ],
                    index_where=text("is_deleted = false"),
                    set_={"value": item.value, "flag": item.flag},
                )
            )


async def mark_sync_failure(session: AsyncSession, reason: str) -> None:
    """Keep stored readings and record why the latest upstream pull failed."""
    now = datetime.now(SHANGHAI)
    rows = (
        (
            await session.execute(
                select(MonitoringStation).where(MonitoringStation.is_deleted.is_(False))
            )
        )
        .scalars()
        .all()
    )
    for station in rows:
        station.last_failure_at = now
        station.last_failure_reason = reason[:200]


async def _station_by_mn(session: AsyncSession, mn: str) -> MonitoringStation | None:
    return (
        await session.execute(
            select(MonitoringStation).where(
                MonitoringStation.mn == mn,
                MonitoringStation.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()


async def _upsert_station(session: AsyncSession, **fields: object) -> MonitoringStation:
    mn = str(fields["mn"])
    station = await _station_by_mn(session, mn)
    if station is None:
        station = MonitoringStation(mn=mn, name=str(fields["name"]))
        session.add(station)
    for key, value in fields.items():
        if key != "mn":
            setattr(station, key, value)
    await session.flush()
    return station


def _station_out(station: MonitoringStation) -> MonitoringStationOut:
    return MonitoringStationOut(
        mn=station.mn,
        name=station.name,
        pollute_type=station.pollute_type,
        pollute_type_name=station.pollute_type_name,
        oper_state=station.oper_state,
        oper_state_name=station.oper_state_name,
        is_online=station.is_online,
        latest_data_time=format_local_time(station.latest_data_time),
        last_sync_at=format_local_time(station.last_sync_at),
        last_failure_reason=station.last_failure_reason,
    )


def _new_id() -> UUID:
    return uuid4()
