"""Pollution-source station list and history queries."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Literal

from app.core.exceptions import AppException
from app.modules.environment.monitoring_client import MonitoringClient
from app.modules.environment.monitoring_factors import factor_display, flag_label
from app.modules.environment.monitoring_schemas import (
    FactorColumnOut,
    MonitoringReadingsOut,
    MonitoringStationOut,
    ReadingRowOut,
    ReadingValueOut,
)

logger = logging.getLogger(__name__)

PAGE_SIZE = 50
REALTIME_SIZE = 20
MAX_PAGES = 40
GRANULARITY_TYPE = {"realtime": 1, "minute": 2, "hour": 3, "day": 4}
RANGE_LIMIT = {
    "minute": timedelta(days=1),
    "hour": timedelta(days=31),
    "day": timedelta(days=366),
}
STATION_ORDER = ("40164001201528", "40164001201532", "61510002100979")
_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
_logged_unknown_codes: set[str] = set()


class MonitoringService:
    def __init__(self, client: MonitoringClient) -> None:
        self._client = client

    async def list_stations(self) -> list[MonitoringStationOut]:
        token = await self._client.login()
        raw_stations = await self._client.list_stations(token)
        begin, end = _realtime_window()
        stations: list[MonitoringStationOut] = []
        for raw in _ordered_stations(raw_stations):
            mn = str(raw.get("mcusn") or "")
            rows, online = await self._client.history_page(
                token,
                mn=mn,
                data_type=1,
                page=1,
                size=1,
                begin=begin,
                end=end,
            )
            latest = str(rows[0].get("dataTime") or "") if rows else None
            oper_state = int(raw.get("operState") or 0)
            stations.append(
                MonitoringStationOut(
                    mn=mn,
                    name=str(raw.get("stationName") or mn),
                    pollute_type=str(raw.get("polluteType") or ""),
                    pollute_type_name=str(raw.get("polluteTypeName") or ""),
                    oper_state=oper_state,
                    oper_state_name="在运" if oper_state == 1 else "停运",
                    is_online=online,
                    latest_data_time=latest or None,
                )
            )
        return stations

    async def readings(
        self,
        *,
        mn: str,
        granularity: Literal["realtime", "minute", "hour", "day"],
        begin: str | None,
        end: str | None,
    ) -> MonitoringReadingsOut:
        if granularity not in GRANULARITY_TYPE:
            raise AppException(status_code=422, message="不支持的数据粒度")
        token = await self._client.login()
        raw_stations = await self._client.list_stations(token)
        station = next(
            (item for item in raw_stations if str(item.get("mcusn") or "") == mn),
            None,
        )
        if station is None:
            raise AppException(status_code=404, message="监测站点不存在")
        if granularity == "realtime":
            query_begin, query_end = _realtime_window()
            pages = [(1, REALTIME_SIZE)]
        else:
            query_begin, query_end = _validated_range(granularity, begin, end)
            pages = []
        rows: list[dict[str, Any]] = []
        online = False
        if granularity == "realtime":
            page_rows, online = await self._client.history_page(
                token,
                mn=mn,
                data_type=GRANULARITY_TYPE[granularity],
                page=pages[0][0],
                size=pages[0][1],
                begin=query_begin,
                end=query_end,
            )
            rows.extend(page_rows)
        else:
            page = 1
            while page <= MAX_PAGES:
                page_rows, online = await self._client.history_page(
                    token,
                    mn=mn,
                    data_type=GRANULARITY_TYPE[granularity],
                    page=page,
                    size=PAGE_SIZE,
                    begin=query_begin,
                    end=query_end,
                )
                if not page_rows:
                    break
                rows.extend(page_rows)
                if len(page_rows) < PAGE_SIZE:
                    break
                page += 1
            else:
                raise AppException(status_code=502, message="污染源监控平台分页未结束")
        columns, reading_rows = _flatten(rows)
        return MonitoringReadingsOut(
            mn=mn,
            station_name=str(station.get("stationName") or mn),
            is_online=online,
            granularity=granularity,
            columns=columns,
            rows=reading_rows,
        )


def _ordered_stations(stations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rank = {mn: index for index, mn in enumerate(STATION_ORDER)}
    return sorted(
        stations,
        key=lambda item: rank.get(str(item.get("mcusn") or ""), len(STATION_ORDER)),
    )


def _realtime_window() -> tuple[str, str]:
    now = datetime.now()
    begin = (now - timedelta(days=30)).strftime("%Y-%m-%d 00:00:00")
    end = (now + timedelta(days=1)).strftime("%Y-%m-%d 23:59:59")
    return begin, end


def _validated_range(
    granularity: str, begin: str | None, end: str | None
) -> tuple[str, str]:
    if not begin or not end:
        raise AppException(status_code=422, message="请填写开始时间和结束时间")
    try:
        start = datetime.strptime(begin, _TIME_FORMAT)
        stop = datetime.strptime(end, _TIME_FORMAT)
    except ValueError as exc:
        raise AppException(
            status_code=422, message="时间格式应为 YYYY-MM-DD HH:MM:SS"
        ) from exc
    if stop < start:
        raise AppException(status_code=422, message="结束时间不能早于开始时间")
    if stop - start > RANGE_LIMIT[granularity]:
        raise AppException(status_code=422, message="查询时间范围超出限制")
    return begin, end


def _flatten(
    rows: list[dict[str, Any]],
) -> tuple[list[FactorColumnOut], list[ReadingRowOut]]:
    columns: list[FactorColumnOut] = []
    seen: set[str] = set()
    reading_rows: list[ReadingRowOut] = []
    for row in rows:
        values: dict[str, ReadingValueOut] = {}
        for factor in row.get("dataList") or []:
            if not isinstance(factor, dict):
                continue
            code = str(factor.get("code") or "")
            if not code:
                continue
            display = factor_display(code, str(factor.get("name") or ""))
            if code not in seen:
                seen.add(code)
                columns.append(
                    FactorColumnOut(code=code, name=display.name, unit=display.unit)
                )
                if code not in _known_codes():
                    _log_unknown_code(code)
            flag = str(factor.get("flag") or "")
            number = _number(factor.get("value"))
            values[code] = ReadingValueOut(
                value=number,
                flag=flag,
                flag_label=flag_label(flag),
            )
        reading_rows.append(
            ReadingRowOut(data_time=str(row.get("dataTime") or ""), values=values)
        )
    return columns, reading_rows


def _number(raw: object) -> float | None:
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, int | float):
        return float(raw)
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            return None
    return None


def _known_codes() -> set[str]:
    from app.modules.environment.monitoring_factors import FACTORS

    return set(FACTORS)


def _log_unknown_code(code: str) -> None:
    if code in _logged_unknown_codes:
        return
    _logged_unknown_codes.add(code)
    logger.warning("污染源监测出现未登记因子编码: %s", code)
