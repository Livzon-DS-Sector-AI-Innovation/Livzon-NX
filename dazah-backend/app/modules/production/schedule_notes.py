"""排产备注行提取：从排产表「备注」行读出"几号减几批、为什么"，生成待确认草稿。

读出来的是草稿，不是结论：

- 只认「备注」行里写明"减 N 批"的条目，其余备注不碰（看板播报照旧读整行）；
- 日期按条目所在周期块的标题换算：写了起止日期的，结束日及以前算结束月、
  更大的日号算开始月；只写月份的（如"2026年09月MC放罐计划"）就是这个月；
- 一条备注写了两天（"15.16号减2批"）就拆成两条，各记一天；
- 罐号、阶段读不到就留空，由登记人补。

每条备注带一个稳定的标识（note_key）：登记或忽略都按它记，以后换表时
同一条备注不再提示；改了文字的备注算新备注，重新提示。
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

STATIN_KEYWORD = {"LV": "洛伐", "MV": "美伐"}
SEED = "seed"
FERMENT = "ferment"
TURN = "turn"
DUMP = "dump"

# 周期块标题：带了起止日期的（FA / 他汀）或只写了月份的（MC / 多拉）
_RANGE_TITLE = re.compile(
    r"(?P<y1>\d{4})\s*年\s*(?P<m1>\d{1,2})\s*月\s*(?P<d1>\d{1,2})\s*日?\s*"
    r"[～~—–－\-至到]\s*(?:(?P<y2>\d{4})\s*年\s*)?"
    r"(?P<m2>\d{1,2})\s*月\s*(?P<d2>\d{1,2})\s*日?"
)
_MONTH_TITLE = re.compile(
    r"(?P<y>\d{4})\s*年\s*(?P<m>\d{1,2})\s*月份?(?!\s*\d{1,2}\s*日)"
)
# 减批条目：「减一批」「减2批」「减十二批」
_CUT = re.compile(
    r"减\s*(?:了)?\s*(\d{1,2}|[一二三四五六七八九]?十[一二三四五六七八九]?"
    r"|[一二两三四五六七八九])\s*批"
)
# 「减」之前的日期：「5号」「15.16号」「15-16号」「11月30号」「2026年1月5号」
_DAY_GROUP = re.compile(
    r"(?:(?:(\d{4})\s*年\s*)?(\d{1,2})\s*月\s*)?"
    r"((?:\d{1,2}\s*[.．、，,~～\-－—至到])*\d{1,2})\s*[号日]"
)
_DAY_SPLIT = re.compile(r"\d{1,2}")
_DAY_RANGE = re.compile(r"\d{1,2}\s*[~～\-－—至到]\s*\d{1,2}")
# 罐号：303A / A301 / B402，以及复合写法 302A/304A、A304/311、303罐
_TANK = re.compile(
    r"(?<![A-Za-z0-9])([A-Z]\d{3}|\d{3}[A-Z])((?:/\d{3}[A-Z]?)*)|(?<!\d)(\d{3})罐"
)
_ITEM_NUMBER = re.compile(r"(\d{1,2})[.．、)）]\s*")
# 序号后面紧跟的内容是不是日期（「15号」「15.16号」）
_DAY_HEAD = re.compile(r"\d{1,2}(?:\s*[.．、，,~～\-－—至到]\s*\d{1,2})*\s*[号日]")
_NOTE_LABEL = re.compile(r"备注[:：]?")
# 周期块标题以年份或车间开头（备注里提到「2026年1月」不算标题）
_TITLE_HEAD = re.compile(r"^(?:\d+车间)?\s*\d{4}\s*年")

_CN_DIGITS = {
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}


@dataclass(frozen=True)
class NoteDraft:
    """一条减批备注落在某一天的草稿。"""

    note_key: str
    text: str
    event_date: date | None
    tank_no: str | None
    stage: str | None
    cut_count: int | None


@dataclass(frozen=True)
class _BlockMonth:
    """备注所在周期块的月份口径；end_day 为空表示整月的块。"""

    year: int
    month: int
    end_day: int | None


def note_key(product_code: str, text: str) -> str:
    """备注标识：产品 + 去掉空白的条目原文；同一句话在任何一版表里标识都一样。"""
    normalized = "".join(text.split())
    return hashlib.blake2b(
        f"{product_code}\n{normalized}".encode(), digest_size=16
    ).hexdigest()


def _count(token: str) -> int:
    if token.isdigit():
        return int(token)
    if "十" in token:
        head, _, tail = token.partition("十")
        return _CN_DIGITS.get(head, 1) * 10 + _CN_DIGITS.get(tail, 0)
    return _CN_DIGITS[token]


def _title_block(row: Sequence[Any]) -> _BlockMonth | None:
    """周期块标题行 → 月份口径；日期表头、数据行（单元格多或带日期）不算标题。"""
    cells = [cell for cell in row if cell is not None and str(cell).strip()]
    if not cells or len(cells) > 3 or any(not isinstance(cell, str) for cell in cells):
        return None
    text = " ".join(cell.strip() for cell in cells)
    if not _TITLE_HEAD.match(text):
        return None
    matched = _RANGE_TITLE.search(text)
    if matched:
        start = matched.groupdict()
        year = start["y2"]
        if year is None:
            # 结束日期没写年份：跨年时结束月比开始月小
            year = int(start["y1"]) + (1 if int(start["m2"]) < int(start["m1"]) else 0)
        return _BlockMonth(int(year), int(start["m2"]), int(start["d2"]))
    matched = _MONTH_TITLE.search(text)
    if matched:
        start = matched.groupdict()
        return _BlockMonth(int(start["y"]), int(start["m"]), None)
    return None


def _previous_month(block: _BlockMonth) -> tuple[int, int]:
    previous = date(block.year, block.month, 1) - timedelta(days=1)
    return previous.year, previous.month


def _day_to_date(
    year: int | None, month: int | None, day: int, block: _BlockMonth | None
) -> date | None:
    """日号 → 日期；跨月的块里，结束日以后的大日号属于上一个月。

    备注自己写了年份 / 月份的以备注为准；都没有又没有周期块标题时换算不出。
    """
    if year is not None:
        if month is None:
            return None
        target_year, target_month = year, month
    elif block is None:
        return None
    elif month is None:
        target_year, target_month = block.year, block.month
        if block.end_day is not None and day > block.end_day:
            target_year, target_month = _previous_month(block)
    elif month != block.month:
        target_year = block.year
        if _previous_month(block)[1] == month:
            target_year = _previous_month(block)[0]
        target_month = month
    else:
        target_year, target_month = block.year, month
    try:
        return date(target_year, target_month, day)
    except ValueError:
        return None


def _days(text: str) -> list[int]:
    """「15.16号」→ [15, 16]；「15-16号」这类区间展开成每一天。"""
    days: list[int] = []
    for part in re.split(r"[.．、，,]", text):
        part = part.strip()
        ranged = _DAY_RANGE.fullmatch(part)
        if ranged:
            start, end = (int(value) for value in _DAY_SPLIT.findall(part))
            if 1 <= start <= end <= 31 and end - start <= 31:
                days.extend(range(start, end + 1))
            continue
        value = _DAY_SPLIT.fullmatch(part)
        if value:
            days.append(int(value.group()))
    return days


def _tanks(text: str) -> list[str]:
    tanks: list[str] = []
    for matched in _TANK.finditer(text):
        first, rest = (matched[3], "") if matched[3] else (matched[1], matched[2])
        tanks.append(first)
        for part in rest.split("/"):
            if not part:
                continue
            # 「A304/311」后面的日号沿用前面的字母；「302A/304A」本身就是完整罐号
            if part.isdigit() and len(part) == 3:
                part = (
                    f"{first[0]}{part}" if first[0].isalpha() else f"{part}{first[-1]}"
                )
            tanks.append(part)
    return list(dict.fromkeys(tanks))


def _stage(text: str) -> str | None:
    if "种子" in text:
        return SEED
    if "倒罐" in text:
        return TURN
    if "放罐" in text:
        return DUMP
    if "发酵" in text:
        return FERMENT
    return None


def _label_column(row: Sequence[Any]) -> int | None:
    """「备注」标签所在的列；不是备注行返回 None。"""
    for index, cell in enumerate(row[:2]):
        if cell is not None and _NOTE_LABEL.fullmatch(str(cell).strip()):
            return index
    return None


def _has_text(cell: Any) -> bool:
    return cell is not None and bool(str(cell).strip())


def _note_lines(row: Sequence[Any], label_column: int | None = None) -> list[str]:
    """备注行 → 条目原文列表：跳过「备注」标签，每个单元格按换行拆开。"""
    lines: list[str] = []
    for index, cell in enumerate(row):
        if cell is None or not isinstance(cell, str):
            continue
        text = cell.strip()
        if index == label_column:
            # 标签格里的「备注」两个字本身不是内容
            text = re.sub(r"^备注[:：]?", "", text).strip()
        # 一格里写了好几条时按换行拆开
        lines.extend(line.strip() for line in text.splitlines() if line.strip())
    return lines


def _strip_item_numbers(lines: list[str]) -> list[str]:
    """去掉条目开头的序号；要整段备注放在一起看，序号是不是 1. 2. 3. 才判得准。"""
    numbers = [_ITEM_NUMBER.match(line) for line in lines]
    sequential = (
        len(lines) >= 2
        and all(number is not None for number in numbers)
        and [int(number[1]) for number in numbers if number]
        == list(range(1, len(lines) + 1))
    )
    # 多条备注依次编号（1. 2. 3.）时去掉序号；其余情况只删「1.303A异常」这种序号，
    # 不删「12.15号减批」里的「12.」——它后面跟着日期，是日号不是序号
    stripped: list[str] = []
    for line, number in zip(lines, numbers, strict=True):
        if number is not None and (
            sequential or not _DAY_HEAD.match(line[number.end() :])
        ):
            line = line[number.end() :]
        stripped.append(line.strip())
    return stripped


def _drafts(text: str, block: _BlockMonth | None, product_code: str) -> list[NoteDraft]:
    """一条减批备注 → 每一天一条草稿；日期读不出时给一条日期待填的草稿。"""
    cut = _CUT.search(text)
    if cut is None:
        return []
    before = text[: cut.start()]
    days: list[tuple[int | None, int | None, int]] = []
    for matched in _DAY_GROUP.finditer(_TANK.sub(" ", before)):
        year = int(matched[1]) if matched[1] else None
        month = int(matched[2]) if matched[2] else None
        days.extend((year, month, day) for day in _days(matched[3]))
    count = _count(cut[1])
    # 一条备注对多天：批数能整除就每天各减几批，除不尽留给登记人自己判断
    per_day: int | None = (
        count // len(days)
        if days and count % len(days) == 0
        else (None if days else count)
    )
    targets = [_day_to_date(*day, block) for day in days] or [None]
    return [
        NoteDraft(
            note_key=note_key(product_code, text),
            text=text,
            event_date=target,
            tank_no="/".join(_tanks(before)) or None,
            stage=_stage(text),
            cut_count=per_day,
        )
        for target in targets
    ]


def product_note_lines(lines: list[str], product: str, title: str) -> list[str]:
    """转产表按备注中的产品分行。无明确归属的备注只跟随单一产品标题。"""
    if product not in STATIN_KEYWORD:
        return lines
    own = STATIN_KEYWORD[product]
    other = "MV" if product == "LV" else "LV"
    foreign = STATIN_KEYWORD[other]
    neutral = own in title and foreign not in title
    result = []
    for line in lines:
        # “美伐减批，检修”是同一条，保留原因；明确切换产品时才在逗号处分开。
        for part in re.split(
            r"[，,；;]\s*(?=(?:\d{1,2}月份?)?(?:美伐|洛伐|MV-|LV-))", line, flags=re.I
        ):
            if foreign in part or other in part.upper():
                continue
            if neutral or own in part or product in part.upper():
                result.append(part)
    return result


def extract_note_drafts(
    rows: Sequence[Sequence[Any] | None], *, product_code: str
) -> list[NoteDraft]:
    """从一版排产表里读出全部减批备注草稿；同一句话重复出现只算一次。"""
    drafts: list[NoteDraft] = []
    seen: set[str] = set()
    block: _BlockMonth | None = None
    title = ""
    index = 0
    while index < len(rows):
        row = rows[index] or []
        if current := _title_block(row):
            block = current
            title = " ".join(str(cell or "") for cell in row)
        label = _label_column(row)
        index += 1
        if label is None:
            continue
        lines = _note_lines(row, label)
        # 「备注」标签只写在第一行，后面每条备注各占一行（标签列留空）；
        # 碰到空行、下一个标签或新的周期块标题为止
        while index < len(rows):
            following = rows[index] or []
            if not any(_has_text(cell) for cell in following):
                break
            if _title_block(following) is not None:
                break
            if len(following) > label and _has_text(following[label]):
                break
            lines.extend(_note_lines(following))
            index += 1
        for line in product_note_lines(_strip_item_numbers(lines), product_code, title):
            if line in seen:
                continue
            seen.add(line)
            drafts.extend(_drafts(line, block, product_code))
    return drafts
