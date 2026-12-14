"""环保首页汇总。监测读当天小时值，隐患读本地副本，巡查只取今天的异常。"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import async_session_factory
from app.core.exceptions import AppException
from app.modules.environment.hazard_ledger import _require_binding as hazard_binding
from app.modules.environment.inspection_ledger import (
    _load_view,
    cell_date,
)
from app.modules.environment.inspection_ledger import (
    _row as inspection_row,
)
from app.modules.environment.inspection_ledger import (
    _stored_tables as inspection_tables,
)
from app.modules.environment.models import HazardLedgerSnapshot
from app.modules.environment.monitoring_factors import flag_label
from app.modules.environment.monitoring_standards import DISCHARGE_LIMITS
from app.modules.environment.monitoring_store import list_local_stations, local_readings

SHANGHAI = ZoneInfo("Asia/Shanghai")
OPEN_PROGRESS = ("未整改", "整改中", "延期整改")
_INSPECTION_TIMEOUT = 8.0
_CACHE_SECONDS = 300.0
_inspection_cache: tuple[str, float, dict[str, object]] | None = None

Status = Literal["ready", "empty", "unbound", "unsynced", "unavailable"]


def _error_code(exc: AppException) -> str:
    detail = exc.detail_msg
    if isinstance(detail, dict):
        return str(detail.get("error_code") or "")
    return ""


def _cell_text(value: object) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        names = [
            str(item.get("name") or "").strip()
            for item in value
            if isinstance(item, dict)
        ]
        return "、".join(name for name in names if name)
    return ""


def _limit_breach(code: str, value: float | None) -> bool:
    limit = DISCHARGE_LIMITS.get(code)
    if limit is None or value is None:
        return False
    if limit.low is not None and value < limit.low:
        return True
    return limit.high is not None and value > limit.high


def _result(code: str, value: float | None, flag: str) -> str:
    if flag == "F":
        return "停运"
    if flag == "D":
        return "故障"
    if flag == "T" or _limit_breach(code, value):
        return "超标"
    if flag == "M":
        return "维护"
    if flag == "C":
        return "校准"
    return "正常"


def _needs_look(result: str) -> bool:
    return result in {"超标", "故障", "停运"}


def _percent(code: str, value: float | None) -> int | None:
    limit = DISCHARGE_LIMITS.get(code)
    if limit is None or value is None or limit.low is not None or not limit.high:
        return None
    return round(value / limit.high * 100)


def _hour_label(stamp: str) -> str:
    if len(stamp) >= 16:
        return stamp[11:16]
    return stamp


async def _monitoring(session: AsyncSession, now: datetime) -> dict[str, object]:
    stations = await list_local_stations(session)
    if not stations:
        return {
            "status": "empty",
            "online_count": 0,
            "station_count": 0,
            "attention_count": 0,
            "stations": [],
        }
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1) - timedelta(seconds=1)
    begin = start.strftime("%Y-%m-%d %H:%M:%S")
    finish = end.strftime("%Y-%m-%d %H:%M:%S")
    built: list[dict[str, object]] = []
    attention_count = 0
    any_hour = False
    for station in stations:
        readings = await local_readings(
            session,
            mn=station.mn,
            granularity="hour",
            begin=begin,
            end=finish,
        )
        factors: dict[str, dict[str, object]] = {}
        for column in readings.columns:
            limit = DISCHARGE_LIMITS.get(column.code)
            factors[column.code] = {
                "code": column.code,
                "name": column.name,
                "unit": column.unit,
                "standard": limit.text if limit is not None else "",
                "low": limit.low if limit is not None else None,
                "high": limit.high if limit is not None else None,
                "points": [],
            }
        rows = sorted(readings.rows, key=lambda item: item.data_time)
        for row in rows:
            label = _hour_label(row.data_time)
            for code, reading in row.values.items():
                factor = factors.get(code)
                if factor is None:
                    continue
                value = reading.value
                flag = reading.flag or ""
                points = factor["points"]
                if isinstance(points, list):
                    points.append(
                        {
                            "time": label,
                            "value": value,
                            "flag": flag,
                            "flag_label": reading.flag_label or flag_label(flag),
                            "result": _result(code, value, flag),
                            "percent": _percent(code, value),
                        }
                    )
        latest_time = ""
        for factor in factors.values():
            points = factor["points"]
            if isinstance(points, list) and points:
                any_hour = True
                stamp = str(points[-1].get("time") or "")
                if stamp > latest_time:
                    latest_time = stamp
        station_attention = False
        if latest_time:
            for factor in factors.values():
                points = factor["points"]
                if not isinstance(points, list) or not points:
                    continue
                if str(points[-1].get("time") or "") != latest_time:
                    continue
                if _needs_look(str(points[-1].get("result") or "")):
                    station_attention = True
        if station_attention:
            attention_count += 1
        built.append(
            {
                "mn": station.mn,
                "name": station.name,
                "is_online": station.is_online,
                "attention": station_attention,
                "factors": list(factors.values()),
            }
        )
    return {
        "status": "ready" if any_hour else "empty",
        "online_count": sum(1 for item in stations if item.is_online),
        "station_count": len(stations),
        "attention_count": attention_count,
        "stations": built,
    }


def _hazard_item(tab: str, values: dict[str, object]) -> dict[str, str] | None:
    progress = _cell_text(values.get("整改进度"))
    if progress not in OPEN_PROGRESS:
        return None
    return {
        "tab": tab,
        "date": _cell_text(values.get("日期")),
        "workshop": _cell_text(values.get("车间")),
        "content": _cell_text(values.get("隐患内容")),
        "level": _cell_text(values.get("隐患分级")),
        "progress": progress,
        "owner": _cell_text(values.get("责任人")),
    }


def _hazard_rank(item: dict[str, str]) -> tuple[int, int]:
    progress_rank = {"未整改": 0, "整改中": 1, "延期整改": 2}
    return (
        0 if item["level"] == "重大" else 1,
        progress_rank.get(item["progress"], 3),
    )


def _counts(items: list[dict[str, str]]) -> dict[str, int]:
    return {
        name: sum(1 for item in items if item["progress"] == name)
        for name in OPEN_PROGRESS
    }


def _tab_block(name: str, items: list[dict[str, str]]) -> dict[str, object]:
    ordered = sorted(items, key=_hazard_rank)
    return {
        "name": name,
        "open_count": len(ordered),
        "major_count": sum(1 for item in ordered if item["level"] == "重大"),
        "counts": _counts(ordered),
        "items": ordered,
    }


async def _hazards(session: AsyncSession) -> dict[str, object]:
    try:
        _model, tables = await hazard_binding(session)
    except AppException as exc:
        if _error_code(exc) == "ENVIRONMENT_HAZARD_UNBOUND":
            return _hazard_status("unbound")
        raise
    stored = (
        (
            await session.execute(
                select(HazardLedgerSnapshot).where(
                    HazardLedgerSnapshot.is_deleted.is_(False)
                )
            )
        )
        .scalars()
        .all()
    )
    by_table = {item.table_id: item for item in stored}
    if not any(by_table.get(table["table_id"]) for table in tables):
        return _hazard_status("unsynced")
    grouped: list[tuple[str, list[dict[str, str]]]] = []
    for table in tables:
        snapshot = by_table.get(table["table_id"])
        name = table.get("tab_name") or ""
        rows = snapshot.rows if snapshot is not None else []
        items: list[dict[str, str]] = []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            values = row.get("values")
            if not isinstance(values, dict):
                continue
            item = _hazard_item(name, values)
            if item is not None:
                items.append(item)
        grouped.append((name, items))
    everything = [item for _name, items in grouped for item in items]
    tabs = [_tab_block("全部", everything)]
    tabs.extend(_tab_block(name, items) for name, items in grouped)
    block = _tab_block("全部", everything)
    return {
        "status": "ready",
        "open_count": block["open_count"],
        "major_count": block["major_count"],
        "tabs": tabs,
    }


def _hazard_status(status: Status) -> dict[str, object]:
    return {
        "status": status,
        "open_count": 0,
        "major_count": 0,
        "tabs": [],
    }


def _inspection_from_views(
    views: list[tuple[str, dict[str, object]]],
    today: str,
) -> dict[str, object]:
    recorded = 0
    exceptions: list[dict[str, str]] = []
    for workshop, view in views:
        rows = view.get("rows")
        if isinstance(rows, list) and any(_row_on_day(row, today) for row in rows):
            recorded += 1
        hits = view.get("hits")
        if not isinstance(hits, list):
            continue
        for hit in hits:
            if not isinstance(hit, dict):
                continue
            condition = str(hit.get("condition") or "")
            day = str(hit.get("date") or "")
            if condition != "gap" and day != today:
                continue
            exceptions.append(
                {
                    "workshop": workshop,
                    "position": str(hit.get("position") or ""),
                    "date": day,
                    "text": str(hit.get("text") or ""),
                }
            )
    today_first = sorted(exceptions, key=lambda item: item["date"] != today)
    return {
        "status": "ready",
        "recorded_count": recorded,
        "workshop_count": len(views),
        "exception_count": len(exceptions),
        "items": today_first[:5],
    }


def _row_on_day(row: object, today: str) -> bool:
    if not isinstance(row, dict):
        return False
    values = row.get("values")
    if not isinstance(values, dict):
        return False
    return cell_date(values.get("日期")) == today


def _inspection_status(status: Status) -> dict[str, object]:
    return {
        "status": status,
        "recorded_count": 0,
        "workshop_count": 0,
        "exception_count": 0,
        "items": [],
    }


def _unread(workshop: str, today: str) -> dict[str, str]:
    return {
        "workshop": workshop,
        "position": "上报",
        "date": today,
        "text": f"{workshop}的巡查记录没有读到",
    }


async def _inspection_live(session: AsyncSession, today: str) -> dict[str, object]:
    model = await inspection_row(session)
    tables = inspection_tables(model)
    if model is None or not str(model.app_token or "").strip() or not tables:
        return _inspection_status("unbound")
    views: list[tuple[str, dict[str, object]]] = []
    missed: list[str] = []
    seen: set[str] = set()
    deadline = time.monotonic() + _INSPECTION_TIMEOUT

    async def pull(own: AsyncSession) -> None:
        for table in tables:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            name = table.get("tab_name") or ""
            try:
                view = await asyncio.wait_for(
                    _load_view(own, table["table_id"]),
                    timeout=remaining,
                )
            except AppException:
                missed.append(name)
            except TimeoutError:
                return
            else:
                views.append((name, view))
            seen.add(table["table_id"])

    try:
        async with async_session_factory() as own:
            await pull(own)
    except TimeoutError:
        pass
    for table in tables:
        if table["table_id"] not in seen:
            missed.append(table.get("tab_name") or "")
    if not views:
        return _inspection_status("unavailable")
    summary = _inspection_from_views(views, today)
    summary["workshop_count"] = len(tables)
    items = summary["items"]
    count = summary["exception_count"]
    if isinstance(items, list) and isinstance(count, int):
        unread = [_unread(name, today) for name in missed if name]
        summary["exception_count"] = count + len(unread)
        summary["items"] = [*unread, *items]
    return summary


async def _inspections(session: AsyncSession, now: datetime) -> dict[str, object]:
    global _inspection_cache
    today = now.date().isoformat()
    cached = _inspection_cache
    if (
        cached is not None
        and cached[0] == today
        and time.monotonic() - cached[1] < _CACHE_SECONDS
    ):
        return cached[2]
    try:
        result = await _inspection_live(session, today)
    except TimeoutError:
        return _inspection_status("unavailable")
    if result["status"] == "ready":
        _inspection_cache = (today, time.monotonic(), result)
    return result


async def load_overview(
    session: AsyncSession, now: datetime | None = None
) -> dict[str, object]:
    moment = now.astimezone(SHANGHAI) if now is not None else datetime.now(SHANGHAI)
    monitoring = await _monitoring(session, moment)
    hazards = await _hazards(session)
    inspections = await _inspections(session, moment)
    return {
        "monitoring": monitoring,
        "hazards": hazards,
        "inspections": inspections,
    }
