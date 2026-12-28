"""排产安排事件（批次时间线的安排部分）。

把各产品的排产表翻译成同一种结构——哪一天、哪个罐、哪个批号、走到哪一步，
供按日期汇总与换表差异比对共用。各产品表头与行布局不同，按产品分别适配：

- FA：扎帐周期块（27 日～次月 26 日），种子罐 / 发酵罐 / 放罐 各占一批号行；
- DR：自然月块，种子 / 发酵 / 放罐 各一批号行 + 罐号行，无时刻；
- MC：自然月块，一级种子罐 / 二级种子罐 / 发酵罐 / 放罐；
- LV / MV：自然月块，种子罐 / 发酵罐（两批一组）/ 倒罐 / 放罐。

批号与罐号的拆分规则沿用看板解析，保证这里读出的安排与看板展示一致。
时间均为排产表上的北京时间（不带时区）。其余产品暂无排产适配，返回空安排。

单个周期块格式异常时跳过该块并记告警，不影响其余块的安排。
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any

from app.modules.production import fermentation_board_service as board

logger = logging.getLogger(__name__)

SEED = "seed"  # 种子接种（单级，或三级发酵的一级种子）
SEED_SECONDARY = "seed2"  # 二级种子接种（三级发酵）
FERMENT = "ferment"  # 进发酵罐（移种）
TURN = "turn"  # 倒罐（两批并罐后继续发酵）
DUMP = "dump"  # 放罐

STAGE_LABELS: dict[str, str] = {
    SEED: "种子",
    SEED_SECONDARY: "二级种子",
    FERMENT: "发酵",
    TURN: "倒罐",
    DUMP: "放罐",
}

_MIDNIGHT = time(0, 0)

# MC 放罐计划块内行偏移（块首为标题行）：+1 序号 +2 一级种子批号 +3 罐号
# +4 时刻 +5 二级种子批号 +6 罐号 +7 时刻；发酵/放罐沿用看板的 _MP_ROW_* 常量。
_MC_SEED_BATCH = 2
_MC_SEED_TANK = 3
_MC_SEED_TIME = 4
_MC_SEED2_BATCH = 5
_MC_SEED2_TANK = 6
_MC_SEED2_TIME = 7

# DR 月度计划块内行偏移（块首为标题行）：+1 日期 +2 菌种 +3 种子批号 +4 种子罐号；
# 发酵/放罐沿用看板的 _DR_ROW_* 常量。
_DR_SEED_BATCH = 3
_DR_SEED_TANK = 4

# 解析排产表时可能遇到的坏数据：行缺失、日期/批号不是预期的值
_PARSE_ERRORS = (IndexError, KeyError, TypeError, ValueError, AttributeError)


@dataclass(frozen=True)
class PlannedEvent:
    """一条排产安排：某批号在某日某刻进入某个罐的某个阶段。"""

    stage: str
    batch_no: str
    tank_no: str
    planned_date: date
    planned_time: time | None = None

    @property
    def at(self) -> datetime:
        """安排时刻；排产表只给日期的按当天 00:00。"""
        return datetime.combine(self.planned_date, self.planned_time or _MIDNIGHT)

    @property
    def sort_key(self) -> tuple[time, str, str]:
        return (self.planned_time or _MIDNIGHT, self.stage, self.batch_no)


@dataclass(frozen=True)
class ProductPlan:
    """一个产品整张排产表的安排，以及排产表覆盖到的日期。"""

    events: tuple[PlannedEvent, ...]
    covered_dates: frozenset[date]


EMPTY_PLAN = ProductPlan(events=(), covered_dates=frozenset())

_BlockParse = tuple[list[PlannedEvent], set[date]]


def _cell(row: list[Any] | None, col: int) -> Any:
    return row[col] if row and col < len(row) else None


def _row_at(rows: list[list[Any]], index: int) -> list[Any]:
    return rows[index] if 0 <= index < len(rows) else []


def _guarded(label: str, parse: Callable[..., _BlockParse], *args: Any) -> _BlockParse:
    """单个周期块解析失败不影响其余块：跳过并记告警。"""
    try:
        return parse(*args)
    except _PARSE_ERRORS as exc:
        logger.warning("排产安排解析失败，已跳过该周期块（%s）: %s", label, exc)
        return [], set()


def _pair(batches: list[str], tanks: list[str]) -> list[tuple[str, str]]:
    """批号与罐号按位置配对；罐号少于批号时沿用最后一个罐。"""
    result: list[tuple[str, str]] = []
    for index, batch_no in enumerate(batches):
        tank = tanks[index] if index < len(tanks) else (tanks[-1] if tanks else "")
        result.append((batch_no, tank))
    return result


def _dr_batches(value: Any) -> list[str]:
    return board._dr_split_batch(value) if board._dr_is_batch_no(value) else []


def _optional_time(value: Any, parse: Callable[[Any], time]) -> time | None:
    """单元格留空返回 None（时刻未定），否则交给各产品的时刻解析。"""
    if value is None or str(value).strip() == "":
        return None
    return parse(value)


def _row_events(
    rows: list[list[Any]],
    start_row: int,
    col_dates: dict[int, date],
    *,
    batch_offset: int,
    tank_offset: int | None,
    time_offset: int | None,
    stage: str,
    split_batch: Callable[[Any], list[str]],
    split_tanks: Callable[[Any], list[str]],
    parse_time: Callable[[Any], time] | None = None,
) -> list[PlannedEvent]:
    """按「批号行 + 罐号行 (+ 时刻行)」的固定行偏移逐列取安排。

    没写罐号或罐号无法识别的批照样保留（罐号留空），避免被误判成减批。
    """
    batch_row = _row_at(rows, start_row + batch_offset)
    tank_row = _row_at(rows, start_row + tank_offset) if tank_offset is not None else []
    time_row = _row_at(rows, start_row + time_offset) if time_offset is not None else []
    events: list[PlannedEvent] = []
    for col, col_date in sorted(col_dates.items()):
        batches = split_batch(_cell(batch_row, col))
        if not batches:
            continue
        tanks = split_tanks(_cell(tank_row, col))
        planned_time = (
            _optional_time(_cell(time_row, col), parse_time)
            if parse_time is not None
            else None
        )
        for batch_no, tank in _pair(batches, tanks):
            events.append(PlannedEvent(stage, batch_no, tank, col_date, planned_time))
    return events


def _timeline_events(
    timeline: dict[str, dict[str, Any]],
) -> list[PlannedEvent]:
    """看板批号时间线（MC / 他汀）→ 进发酵罐 / 倒罐 / 放罐安排。"""
    events: list[PlannedEvent] = []
    for batch in timeline.values():
        batch_no = str(batch["batch_no"])
        if batch["inoculate"] is not None:
            events.append(
                PlannedEvent(
                    FERMENT,
                    batch_no,
                    batch["ferm_tank"] or "",
                    batch["inoculate"].date(),
                    batch["inoculate"].time(),
                )
            )
        turn_at = batch.get("turn_at")
        if turn_at is not None:
            events.append(
                PlannedEvent(
                    TURN,
                    batch_no,
                    batch.get("turn_to") or board._STATIN_TURN_TANK,
                    turn_at.date(),
                    turn_at.time(),
                )
            )
        if batch["dump"] is not None:
            events.append(
                PlannedEvent(
                    DUMP,
                    batch_no,
                    batch["dump_tank"] or "",
                    batch["dump"].date(),
                    batch["dump"].time(),
                )
            )
    return events


def _fa_block(
    rows: list[list[Any]],
    index: int,
    span: tuple[date, date],
    include_untimed: bool = False,
) -> _BlockParse:
    block = {"start_row": index, "start": span[0], "end": span[1], "label": ""}
    days = board.parse_block(rows, block)["days"]
    # 只取写了日期的列：日期行的空列只是占位，不算排产日
    days_row = _row_at(rows, index + board._ROW_DATE)
    events: list[PlannedEvent] = []
    covered: set[date] = set()
    for col, value in enumerate(days_row[2:]):
        if not str(value).strip().isdigit() or col >= len(days):
            continue
        item = days[col]
        day = item["date"]
        covered.add(day)
        if item["seed_batch"] and item["seed_time"]:
            events.append(
                PlannedEvent(
                    SEED, item["seed_batch"], item["seed_tank"], day, item["seed_time"]
                )
            )
        if item["ferm_batch"] and item["ferm_tank"] and item["ferm_time"]:
            events.append(
                PlannedEvent(
                    FERMENT,
                    item["ferm_batch"],
                    item["ferm_tank"],
                    day,
                    item["ferm_time"],
                )
            )
        if item["dump_batch"] and (item["dump_time"] or include_untimed):
            events.append(
                PlannedEvent(
                    DUMP, item["dump_batch"], item["dump_tank"], day, item["dump_time"]
                )
            )
    return events, covered


def _fa_plan(rows: list[list[Any]], *, include_untimed: bool = False) -> ProductPlan:
    events: list[PlannedEvent] = []
    covered: set[date] = set()
    for index, row in enumerate(rows):
        if not row:
            continue
        span = board.parse_period_title(str(row[0]))
        if not span:
            continue
        block_events, block_dates = _guarded(
            f"FA 第 {index + 1} 行周期块", _fa_block, rows, index, span, include_untimed
        )
        events.extend(block_events)
        covered.update(block_dates)
    return ProductPlan(tuple(events), frozenset(covered))


def _dr_block(rows: list[list[Any]], index: int) -> _BlockParse:
    col_dates = board._dr_column_dates(rows, {"start_row": index})
    events: list[PlannedEvent] = []
    for batch_offset, tank_offset, stage in (
        (_DR_SEED_BATCH, _DR_SEED_TANK, SEED),
        (board._DR_ROW_FERM_BATCH, board._DR_ROW_FERM_TANK, FERMENT),
        (board._DR_ROW_DUMP_BATCH, board._DR_ROW_DUMP_TANK, DUMP),
    ):
        events.extend(
            _row_events(
                rows,
                index,
                col_dates,
                batch_offset=batch_offset,
                tank_offset=tank_offset,
                time_offset=None,
                stage=stage,
                split_batch=_dr_batches,
                split_tanks=board._dr_split_tank,
            )
        )
    return events, set(col_dates.values())


def _dr_plan(rows: list[list[Any]]) -> ProductPlan:
    events: list[PlannedEvent] = []
    covered: set[date] = set()
    for index, row in enumerate(rows):
        if not row or not board._dr_title_match(row):
            continue
        block_events, block_dates = _guarded(
            f"DR 第 {index + 1} 行月度块", _dr_block, rows, index
        )
        events.extend(block_events)
        covered.update(block_dates)
    return ProductPlan(tuple(events), frozenset(covered))


def _mc_block(rows: list[list[Any]], index: int) -> _BlockParse:
    col_dates = board._mp_column_dates(rows, index)
    events: list[PlannedEvent] = []
    for batch_offset, tank_offset, time_offset, stage in (
        (_MC_SEED_BATCH, _MC_SEED_TANK, _MC_SEED_TIME, SEED),
        (_MC_SEED2_BATCH, _MC_SEED2_TANK, _MC_SEED2_TIME, SEED_SECONDARY),
    ):
        events.extend(
            _row_events(
                rows,
                index,
                col_dates,
                batch_offset=batch_offset,
                tank_offset=tank_offset,
                time_offset=time_offset,
                stage=stage,
                split_batch=board._mp_split_batch,
                split_tanks=board._dr_split_tank,
                parse_time=lambda value: board._mp_row_time(value, "00:00"),
            )
        )
    return events, set(col_dates.values())


def _mc_plan(rows: list[list[Any]]) -> ProductPlan:
    events: list[PlannedEvent] = []
    covered: set[date] = set()
    for index, row in enumerate(rows):
        if not row or not board._MP_TITLE_RE.search(str(row[0])):
            continue
        block_events, block_dates = _guarded(
            f"MC 第 {index + 1} 行放罐计划块", _mc_block, rows, index
        )
        events.extend(block_events)
        covered.update(block_dates)
    # 进发酵罐与放罐沿用看板的时间线解析（同一套复合批号拆分与默认时刻）
    timeline_events, _ = _guarded(
        "MC 批号时间线",
        lambda: _timeline_with_dates(board._mp_batch_timeline(rows)),
    )
    events.extend(timeline_events)
    return ProductPlan(tuple(events), frozenset(covered))


def _statin_labeled_rows(
    rows: list[list[Any]], start_row: int, end_row: int
) -> dict[str, tuple[int, list[Any]]]:
    """块内「标签 → (行号, 行内容)」，与看板时间线同一套标签识别规则。"""
    labeled: dict[str, tuple[int, list[Any]]] = {}
    for r in range(start_row + 1, end_row):
        row = rows[r] or []
        # 标签一般在首列；日期行例外（首列空、'日期' 在第 1 列）
        label = str(row[0]).strip() if row else ""
        if not label and len(row) > 1:
            label = str(row[1]).strip()
        if label and label not in labeled:
            labeled[label] = (r, row)
    return labeled


def _statin_block(
    rows: list[list[Any]], block: dict[str, Any], block_end: int
) -> _BlockParse:
    labeled = _statin_labeled_rows(rows, block["start_row"], block_end)
    col_dates = board._statin_column_dates(block, labeled.get("日期", (0, []))[1])
    events: list[PlannedEvent] = []
    # 种子罐行写批号、下一行写罐号（罐号行无标签）；接种时刻在带标签的「接种时间」行
    if "种子罐" in labeled:
        seed_index = labeled["种子罐"][0]
        labeled_indexes = {index for index, _ in labeled.values()}
        events.extend(
            _row_events(
                rows,
                seed_index,
                col_dates,
                batch_offset=0,
                tank_offset=None if seed_index + 1 in labeled_indexes else 1,
                time_offset=(
                    labeled["接种时间"][0] - seed_index
                    if "接种时间" in labeled
                    else None
                ),
                stage=SEED,
                split_batch=board._statin_split_batch,
                split_tanks=board._statin_split_tanks,
                parse_time=lambda value: board._statin_row_time(value, "11:00"),
            )
        )
    return events, set(col_dates.values())


def _timeline_with_dates(timeline: dict[str, dict[str, Any]]) -> _BlockParse:
    return _timeline_events(timeline), set()


def _statin_plan(product: str, rows: list[list[Any]]) -> ProductPlan:
    events: list[PlannedEvent] = []
    covered: set[date] = set()
    blocks = board._statin_blocks(rows)
    for position, block in enumerate(blocks):
        following = (
            blocks[position + 1]["start_row"]
            if position + 1 < len(blocks)
            else len(rows)
        )
        block_events, block_dates = _guarded(
            f"{block['keyword']}第 {block['start_row'] + 1} 行月度块",
            _statin_block,
            rows,
            block,
            following,
        )
        events.extend(e for e in block_events if e.batch_no.startswith(product + "-"))
        covered.update(block_dates)
    # 进发酵罐 / 倒罐 / 放罐沿用看板的时间线解析（含倒罐目的罐与默认时刻）
    timeline_events, _ = _guarded(
        "他汀批号时间线",
        lambda: _timeline_with_dates(board._statin_batch_timeline(rows, product)),
    )
    events.extend(timeline_events)
    return ProductPlan(tuple(events), frozenset(covered))


def planned_events(product_code: str, rows: list[list[Any]]) -> ProductPlan:
    """按产品把排产表（存档 rows）翻译成统一的安排事件。"""
    if not rows:
        return EMPTY_PLAN
    if product_code == "DR":
        return _dr_plan(rows)
    if product_code == "MC":
        return _mc_plan(rows)
    if product_code in board._STATIN_KEYWORD:
        return _statin_plan(product_code, rows)
    if product_code == "FA":
        return _fa_plan(rows)
    return EMPTY_PLAN


def planned_dumps(product: str, rows: list[list[Any]]) -> list[PlannedEvent]:
    """填报用原始放罐安排，缺时刻时保留日期，不能使用看板展示默认值。"""
    if product in ("FA", "TY"):
        events = _fa_plan(rows, include_untimed=True).events
    elif product == "MC" or product in board._STATIN_KEYWORD:
        timeline = (
            board._mp_batch_timeline(rows)
            if product == "MC"
            else board._statin_batch_timeline(rows, product)
        )
        return [
            PlannedEvent(
                DUMP,
                number,
                entry["dump_tank"] or "",
                entry["dump"].date(),
                entry["dump"].time() if entry["dump_time_known"] else None,
            )
            for number, entry in timeline.items()
            if entry["dump"]
        ]
    else:
        events = planned_events(product, rows).events
    return [event for event in events if event.stage == DUMP]


def group_by_batch(
    events: Sequence[PlannedEvent],
) -> dict[tuple[str, str], PlannedEvent]:
    """同一批号同一阶段只保留最早的一次（跨周期块重复出现时取最早）。"""
    grouped: dict[tuple[str, str], PlannedEvent] = {}
    for event in events:
        key = (event.stage, event.batch_no)
        known = grouped.get(key)
        if known is None or event.at < known.at:
            grouped[key] = event
    return grouped


BATCH_SPLIT_RE = re.compile(r"[/,，、\s]+")


def batch_matches(pattern: str, batch_no: str) -> bool:
    """人填的批号与排产批号是否同一批。

    登记时可写复合批号或只写编号：'MV-26009/010'、'26314' 都能对上
    'FA26314' 这类批号（按尾号匹配，至少 3 位）。
    """
    target = batch_no.upper()
    for part in BATCH_SPLIT_RE.split(pattern.strip()):
        text = part.upper()
        if text and (text == target or (len(text) >= 3 and target.endswith(text))):
            return True
    return False
