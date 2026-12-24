"""设施巡查：绑定飞书多维表格，并按车间计算曲线和异常。

凭证来自安全管理已保存的飞书应用。
浏览器不接收密钥、人员 open_id 或飞书原文。
记录同步到本地副本。曲线和命中都从本地副本算出，打开页面不再访问飞书。
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Awaitable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from statistics import stdev
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.modules.environment.models import (
    InspectionLedgerConfig,
    InspectionLedgerSnapshot,
)
from app.platform.integrations.feishu.bitable import BitableClient
from app.platform.integrations.feishu.utils import resolve_wiki_bitable_app_token
from app.platform.scheduler import ScheduleConfig, ScheduleStrategy, TaskDefinition

UPSTREAM_FAILURE = "飞书多维表格读取失败"
TREND_SIGMA = 6
GAP_DAYS = 3
_BASE_LINK = re.compile(r"/base/([A-Za-z0-9_-]+)")
_WIKI_LINK = re.compile(r"/wiki/([A-Za-z0-9_-]+)")
_SHANGHAI = ZoneInfo("Asia/Shanghai")
_DATE_MS_MIN = 1_000_000_000_000
_DATE_MS_MAX = 4_000_000_000_000
_UNITS = (
    "mg/m³",
    "hg/m³",
    "m³/h",
    "r/min",
    "PPm",
    "KPa",
    "mV",
    "Hz",
    "Pa",
    "min",
    "℃",
    "PH",
    "HZ",
    "A",
)
_SKIP = {"日期", "上报时间", "原文", "异常情况"}
_ANOMALY = {
    "异常",
    "有异味",
    "未关闭",
    "未清洁",
    "未清理",
    "待清洁",
    "待整改",
    "正压",
    "停机",
    "停运",
    "暂停",
    "未换水",
    "未捡",
}
_NORMAL = {
    "运行正常",
    "正常",
    "清洁",
    "已清理",
    "已清洁",
    "整洁",
    "已打扫清理",
    "已关闭",
    "无异味",
    "无",
    "无扬尘",
    "清澈",
    "已捡",
    "负压",
    "开机",
    "已换水",
    "标准范围内正常波动",
}
_NEUTRAL = {
    "吸附",
    "解析",
    "干燥",
    "正在换水",
    "检修",
    "停炉大修",
    "停炉大修结束烘炉",
}
logger = logging.getLogger(__name__)


def inspection_error(status_code: int, message: str, code: str) -> AppException:
    return AppException(
        status_code=status_code,
        message=message,
        detail={"error_code": code},
    )


def public_upstream_message(exc: Exception) -> str:
    del exc
    return UPSTREAM_FAILURE


def parse_ledger_url(url: str) -> tuple[str, str | None, bool]:
    raw = (url or "").strip()
    if not raw:
        raise inspection_error(422, "请粘贴多维表格链接", "ENVIRONMENT_INSPECTION_LINK")
    parsed = urlparse(raw)
    query = parse_qs(parsed.query).get("table") or ()
    table_id = next(iter(query), None)
    base = _BASE_LINK.search(parsed.path)
    if base:
        return base.group(1), table_id, False
    wiki = _WIKI_LINK.search(parsed.path)
    if wiki:
        return wiki.group(1), table_id, True
    raise inspection_error(422, "链接中未找到多维表格", "ENVIRONMENT_INSPECTION_LINK")


def normalize_tabs(
    app_token: str, tables: list[dict[str, str]]
) -> tuple[str, list[dict[str, str]]]:
    token = app_token.strip()
    if not token:
        raise inspection_error(
            422, "请先解析多维表格链接", "ENVIRONMENT_INSPECTION_TABS"
        )
    cleaned: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in tables:
        table_id = str(item.get("table_id") or "").strip()
        name = str(item.get("tab_name") or "").strip()
        if not table_id or not name:
            raise inspection_error(
                422, "每个页签都要有表格和名称", "ENVIRONMENT_INSPECTION_TABS"
            )
        if table_id in seen:
            raise inspection_error(
                422, "同一张表不能重复作为页签", "ENVIRONMENT_INSPECTION_TABS"
            )
        seen.add(table_id)
        cleaned.append({"table_id": table_id, "tab_name": name})
    if not cleaned:
        raise inspection_error(422, "请至少选择一张表", "ENVIRONMENT_INSPECTION_TABS")
    return token, cleaned


def classify_option(field: str, option: str) -> str:
    """返回 anomaly、normal、neutral、unknown 或 empty。"""
    text = option.strip()
    if not text:
        return "empty"
    if "是否超标" in field:
        if text == "是":
            return "anomaly"
        if text == "否":
            return "normal"
    if "是否达标" in field:
        if text == "否":
            return "anomaly"
        if text == "是":
            return "normal"
    if ("跑冒滴漏" in field or "异味" in field) and text == "有":
        return "anomaly"
    if text in _ANOMALY:
        return "anomaly"
    if text in _NEUTRAL:
        return "neutral"
    if text in _NORMAL:
        return "normal"
    return "unknown"


def unit_of(name: str) -> str:
    for unit in _UNITS:
        if name.endswith(unit):
            return unit
    return ""


def parse_number(value: object) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip().replace(",", "")
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            return None
    if isinstance(value, list) and len(value) == 1:
        item = value[0]
        if isinstance(item, dict):
            return parse_number(item.get("text"))
        return parse_number(item)
    if isinstance(value, dict) and "text" in value:
        return parse_number(value.get("text"))
    return None


def option_values(value: object) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, str):
        text = value.strip()
        return [text] if text else []
    if isinstance(value, list):
        found: list[str] = []
        for item in value:
            if isinstance(item, str) and item.strip():
                found.append(item.strip())
            elif isinstance(item, dict):
                name = str(item.get("name") or item.get("text") or "").strip()
                if name and "file_token" not in item and "id" not in item:
                    found.append(name)
                elif name and "id" not in item:
                    found.append(name)
        return found
    return []


def people_value(value: object) -> list[dict[str, str]] | None:
    """人员只留姓名和头像，不留 open_id。"""
    if isinstance(value, list):
        items = value
    elif isinstance(value, dict):
        items = [value]
    else:
        items = []
    dicts = [item for item in items if isinstance(item, dict)]
    if not dicts or len(dicts) != len(items):
        return None
    if not any(item.get("id") or item.get("en_name") for item in dicts):
        return None
    people: list[dict[str, str]] = []
    for item in dicts:
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        avatar = item.get("avatar_url")
        people.append(
            {
                "name": name,
                "avatar_url": avatar if isinstance(avatar, str) else "",
            }
        )
    return people


def display_value(value: object) -> str:
    """展示文字。人员只留姓名。"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if _DATE_MS_MIN <= value <= _DATE_MS_MAX:
            moment = datetime.fromtimestamp(value / 1000, _SHANGHAI)
            return moment.strftime("%Y-%m-%d")
        return _fmt(float(value))
    if isinstance(value, str):
        if len(value) >= 10 and value[4] == "-" and value[7] == "-" and "T" in value:
            return value[:10]
        return value
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                if item.get("id") or item.get("en_name"):
                    name = str(item.get("name") or "").strip()
                    if name:
                        parts.append(name)
                    continue
                part = str(item.get("text") or item.get("name") or "").strip()
                if part:
                    parts.append(part)
        return "、".join(parts)
    if isinstance(value, dict):
        if value.get("id"):
            return str(value.get("name") or "")
        return str(value.get("text") or value.get("name") or "")
    return ""


def cell_date(value: object) -> str | None:
    shown = display_value(value)
    if len(shown) >= 10 and shown[4] == "-" and shown[7] == "-":
        return shown[:10]
    return None


@dataclass
class InspectionHit:
    date: str
    position: str
    condition: str
    rule_text: str
    text: str


class _ExplanationItem(BaseModel):
    date: str = Field(min_length=10, max_length=10)
    position: str = Field(min_length=1, max_length=100)
    summary: str = Field(min_length=1, max_length=500)


def _fmt(value: float) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".")


def _field_name(field: object) -> str:
    if not isinstance(field, dict):
        return ""
    return str(field.get("field_name") or field.get("name") or "").strip()


def _field_kind(field: dict[str, object]) -> str:
    ui = str(field.get("ui_type") or field.get("kind") or "")
    code = field.get("type")
    if ui in {"Number", "number"} or code == 2:
        return "number"
    if ui in {"SingleSelect", "MultiSelect", "select"} or code in {3, 4}:
        return "select"
    if ui in {"DateTime", "datetime"} or code == 5:
        return "datetime"
    if ui in {"User", "user"} or code in {11, 1003, 1004}:
        return "user"
    if ui in {"Text", "text"} or code == 1:
        return "text"
    return "other"


def _skipped(name: str) -> bool:
    return name in _SKIP or "汇报人" in name


def _hidden_on_page(workshop: str, name: str) -> bool:
    """203 车间从 2026-11-06 起改报次氯酸钠塔 pH，还原电位不再上页面。"""
    return "203" in workshop and "还原电位" in name


def _tone(kind: str) -> str:
    if kind == "anomaly":
        return "abnormal"
    if kind == "normal":
        return "normal"
    if kind == "empty":
        return "empty"
    return "neutral"


def _note_unknown(
    workshop: str, field: str, option: str, seen: set[tuple[str, str]]
) -> None:
    key = (field, option)
    if key in seen:
        return
    seen.add(key)
    logger.info(
        "inspection option workshop=%s field=%s option=%s",
        workshop,
        field,
        option,
    )


# 下限、上限、边界是否仍算合格。
_Band = tuple[float | None, float | None, bool, bool]


def _closed(low: float | None, high: float | None) -> _Band:
    return (low, high, True, True)


def _below(limit: float) -> _Band:
    """合格值必须小于 limit，等于 limit 也算出界。"""
    return (None, limit, True, False)


def _standard_band(workshop: str, name: str) -> _Band | None:
    """有明文标准时返回下限和上限。None 表示这一侧不限制。"""
    if "103" in workshop:
        band = _standard_103(name)
        if band is not None:
            return band
    if "203" in workshop and "次氯酸钠塔" in name and "PH" in name.upper():
        return _closed(7.0, None)
    if "203" in workshop and "温度" in name:
        return _closed(25.0, 35.0)
    heat = "101" in workshop or "102" in workshop
    if heat and "换热器" in name and "温度" in name:
        return _closed(None, 30.0)
    if heat and "还原电位" in name:
        return _closed(200.0, 800.0)
    if "201一" in workshop and "温度" in name:
        return _closed(None, 60.0)
    if "201一" in workshop and "出气" in name and "浓度" in name:
        return _closed(None, 2000.0)
    if "201-3" in workshop and "非甲烷总烃" in name:
        return _closed(None, 60.0)
    if "多拉" in workshop:
        return _standard_duola(name)
    if "201二" in workshop:
        return _standard_201_er(name)
    return None


def _standard_201_er(name: str) -> _Band | None:
    folded = name.upper()
    if "喷淋" in name and "PH" in folded:
        return _closed(10.0, 14.0)
    if "风机转速" in name:
        return _closed(400.0, 800.0)
    if "出口压力" in name:
        return _closed(-200.0, 1000.0)
    if "出口浓度" in name:
        return _closed(None, 2000.0)
    if "机柜正压" in name:
        return _closed(100.0, 300.0)
    return None


def _standard_duola(name: str) -> _Band | None:
    if "污水池" in name and "压力" in name:
        return _closed(None, -10.0)
    if "LEL" in name.upper() and "浓度" in name:
        return _closed(None, 3000.0)
    return None


def _standard_103(name: str) -> _Band | None:
    folded = name.upper()
    if "净空居" in name and "还原电位" in name:
        return _closed(200.0, 1000.0)
    if "螺旋板" in name and "温度" in name:
        return _below(35.0)
    if "通RTO" in folded and "压变" in name:
        return _closed(-1200.0, None)
    if "楼顶" in name and "压变" in name:
        return _closed(-0.3, None)
    if "碱洗塔" in name and "PH" in folded:
        return _closed(10.0, None)
    if "一部" in name and "喷淋塔" in name and "运行小时" in name:
        return _closed(None, 240.0)
    if "二部" in name and "喷淋塔" in name and "运行小时" in name:
        return _closed(None, 144.0)
    if "一部" in name and "净空居" in name and "运行小时" in name:
        return _closed(None, 720.0)
    if "二部" in name and "净空居" in name and "运行小时" in name:
        return _closed(None, 240.0)
    return None


def _limit_lines(workshop: str, name: str, band: _Band) -> list[float]:
    low, high, _, _ = band
    lines = [value for value in (low, high) if value is not None]
    if "多拉" in workshop and "LEL" in name.upper():
        lines.append(3500.0)
    return lines


def _display_standard(workshop: str, name: str, band: _Band) -> str:
    if "多拉" in workshop and "污水池" in name:
        return "负压不低于10"
    if "多拉" in workshop and "LEL" in name.upper():
        return "高报警3000，高高报警3500"
    return _standard_label(band)


def _standard_label(band: _Band) -> str:
    low, high, include_low, include_high = band
    if low is None and high is not None:
        word = "不超过" if include_high else "小于"
        return f"{word}{high:g}"
    if low is not None and high is None:
        word = "不低于" if include_low else "大于"
        return f"{word}{low:g}"
    if low is not None and high is not None:
        return f"{low:g}–{high:g}"
    return ""


def _trend_dates(points: list[tuple[str, float]]) -> set[str]:
    """用该位置全部历史数值，标出均值加减 6 倍标准差以外的日期。"""
    if len(points) < 2:
        return set()
    values = [value for _, value in points]
    center = sum(values) / len(values)
    spread = stdev(values)
    if spread == 0:
        return set()
    low = center - TREND_SIGMA * spread
    high = center + TREND_SIGMA * spread
    return {day for day, value in points if value < low or value > high}


def _outlier_dates(
    points: list[tuple[str, float]],
    band: _Band | None = None,
) -> set[str]:
    """有标准时标出标准以外的点，否则标出均值加减 6 倍标准差以外的点。"""
    if band is None:
        return _trend_dates(points)
    low, high, include_low, include_high = band
    found: set[str] = set()
    for day, value in points:
        under = low is not None and (value < low or (not include_low and value == low))
        over = high is not None and (
            value > high or (not include_high and value == high)
        )
        if under or over:
            found.add(day)
    return found


def build_view(
    workshop: str,
    fields: Sequence[object],
    records: list[dict[str, object]],
    *,
    today: date,
) -> dict[str, object]:
    named = [(field, _field_name(field)) for field in fields]
    columns = [
        name
        for _, name in named
        if name and name != "原文" and not _hidden_on_page(workshop, name)
    ]
    ordered = [name for name in ("日期",) if name in columns]
    ordered.extend(name for name in columns if name not in ordered)
    kinds = {
        name: _field_kind(field) if isinstance(field, dict) else "other"
        for field, name in named
        if name
    }
    dated: list[tuple[str, str, dict[str, object]]] = []
    undated: list[tuple[str, dict[str, object]]] = []
    for record in records:
        raw_fields = record.get("fields")
        values = raw_fields if isinstance(raw_fields, dict) else {}
        record_id = str(record.get("record_id") or "")
        day = cell_date(values.get("日期")) or cell_date(values.get("上报时间"))
        if day:
            dated.append((day, record_id, values))
        else:
            undated.append((record_id, values))
    dated.sort(key=lambda item: item[0])
    rows: list[dict[str, object]] = []
    for day, record_id, values in reversed(dated):
        rows.append(_public_row(record_id, ordered, values))
    for record_id, values in undated:
        rows.append(_public_row(record_id, ordered, values))

    by_date: dict[str, dict[str, object]] = {}
    for day, _, values in dated:
        by_date[day] = values
    days = sorted(by_date)
    unknown: set[tuple[str, str]] = set()
    hits: list[InspectionHit] = []
    status: list[dict[str, object]] = []
    numeric: list[dict[str, object]] = []

    for name in ordered:
        if _skipped(name):
            continue
        kind = kinds.get(name, "other")
        if kind == "select":
            points: list[dict[str, str]] = []
            for day in days:
                options = option_values(by_date[day].get(name))
                if not options:
                    points.append({"date": day, "value": "", "tone": "empty"})
                    continue
                tones = [classify_option(name, option) for option in options]
                for option, tone in zip(options, tones, strict=True):
                    if tone == "unknown":
                        _note_unknown(workshop, name, option, unknown)
                    if tone == "anomaly":
                        _add_hit(
                            hits,
                            InspectionHit(
                                date=day,
                                position=name,
                                condition="anomaly",
                                rule_text=f"{workshop}的{name}在{day}为{option}",
                                text=f"{workshop}的{name}在{day}为{option}",
                            ),
                        )
                shown = "、".join(options)
                tone = "abnormal" if "anomaly" in tones else _tone(tones[0])
                points.append({"date": day, "value": shown, "tone": tone})
            status.append({"name": name, "points": points})
            continue
        if kind not in {"number", "text"}:
            continue
        series: list[dict[str, object]] = []
        parsed: list[tuple[str, float]] = []
        for day in days:
            number = parse_number(by_date[day].get(name))
            if number is None:
                continue
            parsed.append((day, number))
        band = _standard_band(workshop, name)
        outliers = _outlier_dates(parsed, band)
        trends = _trend_dates(parsed) - outliers
        for day, number in parsed:
            series.append(
                {
                    "date": day,
                    "value": number,
                    "outlier": day in outliers,
                    "trend": day in trends,
                }
            )
        if kind == "text" and not series:
            continue
        if kind == "number" or series:
            standard = _display_standard(workshop, name, band) if band else ""
            numeric.append(
                {
                    "name": name,
                    "unit": unit_of(name),
                    "standard": standard,
                    "limits": _limit_lines(workshop, name, band) if band else [],
                    "points": series,
                }
            )
            if not _off_chart(workshop, name):
                _numeric_hits(workshop, name, series, standard, hits)

    for day, values in ((item[0], item[2]) for item in dated):
        note = display_value(values.get("异常情况")).strip()
        if not note:
            continue
        _add_hit(
            hits,
            InspectionHit(
                date=day,
                position="异常情况",
                condition="anomaly",
                rule_text=f"{workshop}在{day}记录异常情况：{note}",
                text=f"{workshop}在{day}记录异常情况：{note}",
            ),
        )

    if days:
        latest = date.fromisoformat(days[-1])
        missing = (today - latest).days
        if missing > GAP_DAYS:
            text = f"{workshop}已有{missing}天没有新的巡查记录，最近一条是{days[-1]}"
            _add_hit(
                hits,
                InspectionHit(
                    date=days[-1],
                    position="上报",
                    condition="gap",
                    rule_text=text,
                    text=text,
                ),
            )
    hits.sort(key=lambda item: (item.date, item.position, item.condition))
    return {
        "columns": ordered,
        "rows": rows,
        "numeric": numeric,
        "status": status,
        "hits": [_hit_payload(item) for item in hits],
    }


def _present_value(value: object) -> object:
    people = people_value(value)
    if people is not None:
        return people
    return display_value(value)


def _public_row(
    record_id: str, columns: list[str], values: dict[str, object]
) -> dict[str, object]:
    return {
        "record_id": record_id,
        "values": {name: _present_value(values.get(name)) for name in columns},
    }


async def _fill_avatars(session: AsyncSession, rows: list[dict[str, object]]) -> None:
    pending: list[dict[str, str]] = []
    for row in rows:
        values = row.get("values")
        if not isinstance(values, dict):
            continue
        for value in values.values():
            if not isinstance(value, list):
                continue
            for person in value:
                if (
                    isinstance(person, dict)
                    and person.get("name")
                    and not person.get("avatar_url")
                ):
                    pending.append(person)
    if not pending:
        return
    from app.modules.hr.public_api import get_cached_feishu_avatars_by_name

    try:
        avatars = await get_cached_feishu_avatars_by_name(
            session, {str(person["name"]) for person in pending}
        )
    except Exception:
        return
    for person in pending:
        avatar = avatars.get(str(person["name"]))
        if isinstance(avatar, str) and avatar:
            person["avatar_url"] = avatar


def _add_hit(hits: list[InspectionHit], hit: InspectionHit) -> None:
    key = (hit.date, hit.position, hit.condition)
    if any((item.date, item.position, item.condition) == key for item in hits):
        return
    hits.append(hit)


def _off_chart(workshop: str, name: str) -> bool:
    """图上不展示的列，也不进入异常列表。"""
    return (
        _hidden_on_page(workshop, name)
        or _blank_on_page(name)
        or "时长" in name
        or "运行时间" in name
        or "已运行小时" in name
    )


def _numeric_hits(
    workshop: str,
    name: str,
    series: list[dict[str, object]],
    standard: str,
    hits: list[InspectionHit],
) -> None:
    """数值异常跟曲线同一套判定：先看标准，再看当前全部历史的 6 倍标准差。"""
    for point in series:
        day = str(point.get("date") or "")
        value = point.get("value")
        if not day or not isinstance(value, (int, float)):
            continue
        if point.get("outlier"):
            label = "超出标准" if standard else "超出趋势"
            text = f"{workshop}的{name}在{day}为{_fmt(float(value))}，{label}"
            condition = "anomaly"
        elif point.get("trend"):
            text = f"{workshop}的{name}在{day}为{_fmt(float(value))}，超出趋势"
            condition = "trend"
        else:
            continue
        _add_hit(
            hits,
            InspectionHit(
                date=day,
                position=name,
                condition=condition,
                rule_text=text,
                text=text,
            ),
        )


def _hit_payload(hit: InspectionHit) -> dict[str, str]:
    return {
        "date": hit.date,
        "position": hit.position,
        "condition": hit.condition,
        "rule_text": hit.rule_text,
        "text": hit.text,
    }


def _stored_tables(model: InspectionLedgerConfig | None) -> list[dict[str, str]]:
    if model is None or not isinstance(model.tables, list):
        return []
    tables: list[dict[str, str]] = []
    for item in model.tables:
        if not isinstance(item, dict):
            continue
        table_id = str(item.get("table_id") or "").strip()
        name = str(item.get("tab_name") or "").strip()
        if table_id and name:
            tables.append({"table_id": table_id, "tab_name": name})
    return tables


async def _row(session: AsyncSession) -> InspectionLedgerConfig | None:
    return (
        (
            await session.execute(
                select(InspectionLedgerConfig).where(
                    InspectionLedgerConfig.is_deleted.is_(False)
                )
            )
        )
        .scalars()
        .first()
    )


async def _credentials(session: AsyncSession) -> tuple[str, str]:
    from app.modules.safety.public_api import shared_feishu_credentials

    credentials = await shared_feishu_credentials(session)
    if credentials is None:
        raise inspection_error(
            422,
            "请先在安全管理中保存飞书应用凭证",
            "ENVIRONMENT_INSPECTION_CREDENTIALS",
        )
    return credentials


def _client(app_token: str, app_id: str, app_secret: str) -> BitableClient:
    return BitableClient(app_token=app_token, app_id=app_id, app_secret=app_secret)


async def _call[T](awaitable: Awaitable[T]) -> T:
    try:
        return await awaitable
    except AppException as exc:
        if exc.status_code < 500:
            raise
        raise AppException(
            status_code=502,
            message=public_upstream_message(exc),
            detail={"error_code": "ENVIRONMENT_INSPECTION_UPSTREAM"},
        ) from exc
    except Exception as exc:
        raise AppException(
            status_code=502,
            message=public_upstream_message(exc),
            detail={"error_code": "ENVIRONMENT_INSPECTION_UPSTREAM"},
        ) from exc


def _off_notice(workshop: str, name: str) -> bool:
    return (
        _skipped(name)
        or "时长" in name
        or "运行时间" in name
        or "已运行小时" in name
        or ("多拉" in workshop and "尾气喷淋塔" in name)
        or _hidden_on_page(workshop, name)
    )


def _latest_day(view: dict[str, object]) -> str:
    rows = view.get("rows")
    if not isinstance(rows, list):
        return ""
    days: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        values = row.get("values")
        if not isinstance(values, dict):
            continue
        day = values.get("日期")
        if isinstance(day, str) and len(day) >= 10:
            days.append(day[:10])
    return max(days) if days else ""


def inspection_notice(
    workshops: Sequence[tuple[str, dict[str, object]]],
    today: date,
) -> list[str]:
    """按车间各写一条。同一条里同时有超出标准和未巡查。没有内容的车间不写。"""
    return [
        text
        for workshop, view in workshops
        if (text := _workshop_notice(workshop, view, today))
    ]


def _workshop_notice(workshop: str, view: dict[str, object], today: date) -> str:
    day = today.isoformat()
    breaches: list[str] = []
    missing: list[str] = []
    latest = _latest_day(view)
    if latest != day:
        if latest:
            missing.append(
                _missing_block(day, "巡查记录", f"今天没有巡查记录，最近一条是{latest}")
            )
        else:
            missing.append(_missing_block(day, "巡查记录", "今天没有巡查记录"))
    _notice_lines(workshop, view, day, breaches, missing, blanks=latest == day)
    if not breaches and not missing:
        return ""
    lines = [f"车间：{workshop}", f"日期：{day}"]
    if breaches:
        lines.append("超出标准")
        lines.extend(_numbered(breaches))
    if missing:
        lines.append("未巡查")
        lines.extend(_numbered(missing))
    return "\n".join(lines)


def _numbered(items: list[str]) -> list[str]:
    if len(items) <= 1:
        return items
    return [f"{index}.\n{item}" for index, item in enumerate(items, start=1)]


def _notice_lines(
    workshop: str,
    view: dict[str, object],
    day: str,
    breaches: list[str],
    missing: list[str],
    *,
    blanks: bool,
) -> None:
    numeric = view.get("numeric")
    if isinstance(numeric, list):
        for series in numeric:
            if not isinstance(series, dict):
                continue
            name = str(series.get("name") or "")
            if not name or _off_notice(workshop, name):
                continue
            points = series.get("points")
            today_points = _points_on(points, day)
            idle = _idle_tower(workshop, view, day, name)
            standard = str(series.get("standard") or "")
            if blanks and not today_points and not idle and not _blank_on_page(name):
                missing.append(_missing_block(day, name, "未巡查", standard))
            if not standard or not isinstance(points, list):
                continue
            for point in points:
                if not isinstance(point, dict) or not point.get("outlier"):
                    continue
                breaches.append(_breach_block(name, series, point, standard))
    status = view.get("status")
    if not isinstance(status, list):
        return
    for series in status:
        if not isinstance(series, dict):
            continue
        name = str(series.get("name") or "")
        if (
            not blanks
            or not name
            or _off_notice(workshop, name)
            or _blank_on_page(name)
            or _idle_tower(workshop, view, day, name)
        ):
            continue
        points = _points_on(series.get("points"), day)
        if not points or not str(points[-1].get("value") or "").strip():
            missing.append(_missing_block(day, name, "未巡查"))


def _points_on(raw: object, day: str) -> list[dict[str, object]]:
    if not isinstance(raw, list):
        return []
    return [
        point for point in raw if isinstance(point, dict) and point.get("date") == day
    ]


def _idle_tower(workshop: str, view: dict[str, object], day: str, name: str) -> bool:
    """201一的两座塔轮流运行，没在运行的那座不算未巡查。"""
    if "201一" not in workshop:
        return False
    prefix = "A塔" if "A塔" in name else "B塔" if "B塔" in name else ""
    if not prefix:
        return False
    values = _values_on(view, day)
    a_on = _tower_on(_field_text(values, "A塔状态"))
    b_on = _tower_on(_field_text(values, "B塔状态"))
    if a_on == b_on:
        a_on = _tower_has_number(view, day, "A塔")
        b_on = _tower_has_number(view, day, "B塔")
    if a_on and not b_on:
        return prefix == "B塔"
    if b_on and not a_on:
        return prefix == "A塔"
    return False


def _values_on(view: dict[str, object], day: str) -> dict[str, object]:
    rows = view.get("rows")
    if not isinstance(rows, list):
        return {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        values = row.get("values")
        if not isinstance(values, dict):
            continue
        stamp = values.get("日期")
        if isinstance(stamp, str) and stamp[:10] == day:
            return values
    return {}


def _field_text(values: dict[str, object], name: str) -> str:
    value = values.get(name)
    if isinstance(value, str):
        return value.strip()
    return ""


def _tower_on(status: str) -> bool:
    if not status or any(word in status for word in ("干燥", "解析", "停运", "停止")):
        return False
    return "运行" in status or any(word in status for word in ("吸附", "开机"))


def _tower_has_number(view: dict[str, object], day: str, prefix: str) -> bool:
    numeric = view.get("numeric")
    if not isinstance(numeric, list):
        return False
    for series in numeric:
        if not isinstance(series, dict) or prefix not in str(series.get("name") or ""):
            continue
        if _points_on(series.get("points"), day):
            return True
    return False


def _breach_block(
    name: str,
    series: dict[str, object],
    point: dict[str, object],
    standard: str,
) -> str:
    value = point.get("value")
    shown = f"{value:g}" if isinstance(value, (int, float)) else str(value)
    unit = str(series.get("unit") or "")
    suffix = f" {unit}" if unit else ""
    return "\n".join(
        [
            f"时间：{point.get('date')}",
            f"项目：{name}",
            f"当前值：{shown}{suffix}",
            "判定：超出标准",
            f"标准：{standard}",
        ]
    )


def _missing_block(day: str, name: str, verdict: str, standard: str = "") -> str:
    lines = [f"时间：{day}", f"项目：{name}", f"判定：{verdict}"]
    if standard:
        lines.append(f"标准：{standard}")
    return "\n".join(lines)


def _stored_recipients(model: InspectionLedgerConfig | None) -> list[dict[str, str]]:
    if model is None or not isinstance(model.recipients, list):
        return []
    people: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in model.recipients:
        if not isinstance(item, dict):
            continue
        table_id = str(item.get("table_id") or "").strip()
        open_id = str(item.get("feishu_open_id") or "").strip()
        name = str(item.get("display_name") or "").strip()
        if not table_id or not open_id or not name or (table_id, open_id) in seen:
            continue
        seen.add((table_id, open_id))
        people.append(
            {
                "table_id": table_id,
                "feishu_open_id": open_id,
                "display_name": name,
            }
        )
    return people


def _clean_recipients(raw: list[dict[str, str]]) -> list[dict[str, str]]:
    from app.modules.environment.settings_service import require_sendable_recipient

    people: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in raw:
        table_id = str(item.get("table_id") or "").strip()
        open_id = str(item.get("feishu_open_id") or "").strip()
        name = str(item.get("display_name") or "").strip()
        if not table_id:
            raise inspection_error(
                422,
                "通知接收人必须对应车间",
                "ENVIRONMENT_INSPECTION_RECIPIENT",
            )
        require_sendable_recipient(open_id=open_id, name=name)
        key = (table_id, open_id)
        if key in seen:
            continue
        seen.add(key)
        people.append(
            {
                "table_id": table_id,
                "feishu_open_id": open_id,
                "display_name": name,
            }
        )
    return people


def clean_notify_time(value: str) -> str:
    text = value.strip()
    if not text:
        return ""
    if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", text) is None:
        raise inspection_error(
            422, "通知时间要写成 08:30 这样", "ENVIRONMENT_INSPECTION_TIME"
        )
    return text


def notify_is_due(
    notify_time: str, now: datetime, last_notified_on: date | None
) -> bool:
    """到设定时间后的当天都算到点。已经发完的日期不再发。"""
    if last_notified_on == now.date():
        return False
    text = notify_time.strip()
    if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", text) is None:
        return False
    hour, minute = text.split(":")
    return (now.hour, now.minute) >= (int(hour), int(minute))


def _blank_on_page(name: str) -> bool:
    """页面上拿掉的列不再因为空白算未巡查，有超标读数时仍通知。"""
    return "环保螺旋板" in name or "螺旋板温度是否超标" in name


def config_payload(model: InspectionLedgerConfig | None) -> dict[str, object]:
    tested = model.last_tested_at if model is not None else None
    return {
        "app_token": model.app_token if model else "",
        "tables": _stored_tables(model),
        "recipients": _stored_recipients(model),
        "notify_time": model.notify_time if model else "",
        "last_tested_at": tested.isoformat() if tested else None,
        "last_test_status": model.last_test_status if model else "",
        "last_test_error": model.last_test_error if model else "",
    }


async def read_config(session: AsyncSession) -> dict[str, object]:
    return config_payload(await _row(session))


async def save_config(
    session: AsyncSession,
    *,
    app_token: str,
    tables: list[dict[str, str]],
    recipients: list[dict[str, str]] | None = None,
    notify_time: str | None = None,
) -> dict[str, object]:
    token, cleaned = normalize_tabs(app_token, tables)
    people = None if recipients is None else _clean_recipients(recipients)
    clock = None if notify_time is None else clean_notify_time(notify_time)
    model = await _row(session)
    if model is None:
        model = InspectionLedgerConfig(
            app_token=token,
            tables=cleaned,
            recipients=people or [],
            notify_time=clock or "",
        )
        session.add(model)
    else:
        model.app_token = token
        model.tables = cleaned
        if people is not None:
            model.recipients = people
        if clock is not None:
            model.notify_time = clock
    await session.commit()
    return config_payload(model)


async def resolve_ledger_url(session: AsyncSession, url: str) -> dict[str, object]:
    token, table_id, is_wiki = parse_ledger_url(url)
    app_id, secret = await _credentials(session)
    if is_wiki:
        token = await _call(
            resolve_wiki_bitable_app_token(
                app_id=app_id, app_secret=secret, node_token=token
            )
        )
    client = _client(token, app_id, secret)
    listed = await _call(client.list_tables())
    tables = [
        {
            "table_id": str(item.get("table_id") or ""),
            "table_name": str(item.get("name") or ""),
        }
        for item in listed
        if isinstance(item, dict) and item.get("table_id")
    ]
    return {"app_token": token, "table_id": table_id, "tables": tables}


async def _require_binding(
    session: AsyncSession,
) -> tuple[InspectionLedgerConfig, list[dict[str, str]]]:
    model = await _row(session)
    tables = _stored_tables(model)
    if model is None or not model.app_token.strip() or not tables:
        raise inspection_error(
            422, "尚未在环保设置中绑定巡查台账", "ENVIRONMENT_INSPECTION_UNBOUND"
        )
    return model, tables


async def test_config(session: AsyncSession) -> dict[str, object]:
    model, tables = await _require_binding(session)
    app_id, secret = await _credentials(session)
    checked = datetime.now(UTC)
    client = _client(model.app_token, app_id, secret)
    try:
        for table in tables:
            fields = await client.list_fields(table["table_id"])
            if not isinstance(fields, list):
                raise RuntimeError("field list")
    except Exception as exc:
        model.last_tested_at = checked
        model.last_test_status = "failed"
        model.last_test_error = public_upstream_message(exc)
        await session.commit()
        return {"success": False, "message": model.last_test_error}
    model.last_tested_at = checked
    model.last_test_status = "success"
    model.last_test_error = ""
    await session.commit()
    return {"success": True, "message": f"绑定正常，已读取 {len(tables)} 张表的字段"}


async def list_tabs(session: AsyncSession) -> list[dict[str, str]]:
    _, tables = await _require_binding(session)
    return tables


async def _selected(
    session: AsyncSession, table_id: str
) -> tuple[InspectionLedgerConfig, str, str]:
    model, tables = await _require_binding(session)
    selected = table_id.strip()
    match = next((item for item in tables if item["table_id"] == selected), None)
    if match is None:
        raise inspection_error(
            422, "这张表不在已保存的页签里", "ENVIRONMENT_INSPECTION_TABLE"
        )
    return model, selected, match["tab_name"]


async def _snapshot(
    session: AsyncSession, table_id: str
) -> InspectionLedgerSnapshot | None:
    return (
        (
            await session.execute(
                select(InspectionLedgerSnapshot).where(
                    InspectionLedgerSnapshot.table_id == table_id,
                    InspectionLedgerSnapshot.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .first()
    )


async def _fetch_table(
    session: AsyncSession, table_id: str
) -> tuple[list[object], list[dict[str, object]]]:
    model, selected, _workshop = await _selected(session, table_id)
    app_id, secret = await _credentials(session)
    client = _client(model.app_token, app_id, secret)
    fields = await _call(client.list_fields(selected))
    records: list[dict[str, object]] = []
    page_token: str | None = None
    for _ in range(40):
        page = await _call(
            client.search_records_page(
                selected, page_size=200, page_token=page_token, timeout=30
            )
        )
        for item in page["items"]:
            if not isinstance(item, dict):
                continue
            raw_fields = item.get("fields")
            records.append(
                {
                    "record_id": str(item.get("record_id") or ""),
                    "fields": raw_fields if isinstance(raw_fields, dict) else {},
                }
            )
        if not page["has_more"] or not page["page_token"]:
            break
        page_token = page["page_token"]
    raw_fields = fields if isinstance(fields, list) else []
    field_list: list[object] = list(raw_fields)
    return field_list, records


async def _load_view(session: AsyncSession, table_id: str) -> dict[str, object]:
    _model, selected, workshop = await _selected(session, table_id)
    stored = await _snapshot(session, selected)
    if stored is None:
        raise inspection_error(
            422, "巡查台账尚未同步", "ENVIRONMENT_INSPECTION_UNSYNCED"
        )
    fields = stored.fields if isinstance(stored.fields, list) else []
    records = stored.records if isinstance(stored.records, list) else []
    return build_view(
        workshop,
        fields,
        [item for item in records if isinstance(item, dict)],
        today=datetime.now(_SHANGHAI).date(),
    )


async def sync_ledger(session: AsyncSession) -> dict[str, object]:
    """从飞书拉已保存的车间表，写入本地副本。单张表失败时保留上一份副本。"""
    _model, tables = await _require_binding(session)
    synced_at = datetime.now(UTC)
    synced: list[str] = []
    failed: list[str] = []
    for table in tables:
        table_id = table["table_id"]
        try:
            fields, records = await _fetch_table(session, table_id)
        except AppException:
            failed.append(table["tab_name"])
            continue
        stored = await _snapshot(session, table_id)
        field_rows = [item for item in fields if isinstance(item, dict)]
        if stored is None:
            stored = InspectionLedgerSnapshot(
                table_id=table_id,
                tab_name=table["tab_name"],
                fields=field_rows,
                records=records,
                synced_at=synced_at,
            )
            session.add(stored)
        else:
            stored.tab_name = table["tab_name"]
            stored.fields = field_rows
            stored.records = records
            stored.synced_at = synced_at
        synced.append(table_id)
    kept = {item["table_id"] for item in tables}
    current = (
        (
            await session.execute(
                select(InspectionLedgerSnapshot).where(
                    InspectionLedgerSnapshot.is_deleted.is_(False)
                )
            )
        )
        .scalars()
        .all()
    )
    for item in current:
        if item.table_id not in kept:
            item.is_deleted = True
    await session.commit()
    message = f"已同步 {len(synced)} 张表"
    if failed:
        message += "，未更新：" + "、".join(failed)
    return {"synced": len(synced), "failed": failed, "message": message}


async def run_inspection_snapshot_sync() -> None:
    from app.core.database import async_session_factory

    async with async_session_factory() as session:
        try:
            await sync_ledger(session)
        except AppException:
            return
        except Exception:
            await session.rollback()


inspection_snapshot_task = TaskDefinition(
    name="environment.inspection_snapshot",
    schedule=ScheduleConfig(strategy=ScheduleStrategy.CRON, expression="25 * * * *"),
    coro=run_inspection_snapshot_sync,
    timeout_seconds=180,
    module="environment",
)


async def list_records(session: AsyncSession, table_id: str) -> dict[str, object]:
    view = await _load_view(session, table_id)
    rows = view["rows"]
    if isinstance(rows, list):
        await _fill_avatars(session, rows)
    return {"columns": view["columns"], "rows": rows}


async def list_series(session: AsyncSession, table_id: str) -> dict[str, object]:
    view = await _load_view(session, table_id)
    return {"numeric": view["numeric"], "status": view["status"]}


async def explain_hits(hits: list[dict[str, str]]) -> list[dict[str, str]]:
    if not hits:
        return hits
    try:
        from app.core.llm import llm_client
    except Exception as exc:
        logger.info("inspection explanation kept rule text: %s", type(exc).__name__)
        return hits
    payload = [
        {"date": item["date"], "position": item["position"], "rule": item["rule_text"]}
        for item in hits
    ]
    try:
        raw = await llm_client.chat_json(
            [
                {
                    "role": "user",
                    "content": (
                        "这些巡查命中已经由规则确定，不要改变判定，也不要新增命中。"
                        "为每条写一句中文说明。"
                        "只返回 JSON："
                        '{"items":[{"date":"","position":"","summary":""}]}。'
                        f"命中：{json.dumps(payload, ensure_ascii=False)}"
                    ),
                }
            ],
            expected_keys=["items"],
            config_type="text",
            timeout=20,
        )
    except Exception as exc:
        logger.info("inspection explanation kept rule text: %s", type(exc).__name__)
        return hits
    items = raw.get("items") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        return hits
    summaries: dict[tuple[str, str], str] = {}
    allowed = {(item["date"], item["position"]) for item in hits}
    for item in items:
        try:
            parsed = _ExplanationItem.model_validate(item)
        except ValidationError:
            continue
        key = (parsed.date, parsed.position)
        if key in allowed:
            summaries[key] = parsed.summary.strip()
    return [
        {**item, "text": summaries.get((item["date"], item["position"]), item["text"])}
        for item in hits
    ]


async def list_analysis(
    session: AsyncSession, table_id: str, *, explain: bool
) -> dict[str, object]:
    view = await _load_view(session, table_id)
    hits = view["hits"]
    if not isinstance(hits, list):
        hits = []
    typed = [item for item in hits if isinstance(item, dict)]
    if explain and typed:
        typed = await explain_hits(typed)
    return {"hits": typed}
