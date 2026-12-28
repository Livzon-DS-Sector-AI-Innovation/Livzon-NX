"""看板「批次实时状态」：一个批号一行，从种子到放罐。

把批次时间线（排产安排）接上实际移种 / 放罐时刻、发酵罐检修标注和异常登记，
展示待接种和在途批次。只读组装：罐状态、KPI、产量录入仍走原有管线，互不影响。

接种（缺少种子安排时按进罐）前 24 小时开始展示，放罐窗口结束后移除。
确认移种 / 录入的实际时刻已到就用实际值，没到或没录的按排产值推演。
只给日期的排产（DR）按前一天零点开始展示，放罐当天算放罐中，次日算结束。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from app.modules.production import fermentation_board_service as board
from app.modules.production import schedule_anomaly_service
from app.modules.production import schedule_planned_events as timeline
from app.modules.production.schedule_anomaly_models import ScheduleAnomalyRecord
from app.modules.production.schedule_planned_events import PlannedEvent

# 异常类型「弃种」：种子阶段登记后，该批在看板上标红、批号划掉
ABANDONED = "abandoned"

PREVIEW_WINDOW = timedelta(hours=24)

# 有时刻的放罐按 2 小时作业窗口算放罐中（与罐状态一致）；
# 只给日期的放罐（DR）当天都算放罐中
DUMP_WINDOW = timedelta(hours=2)
DAY_WINDOW = timedelta(days=1)

# 排产没写放罐的批次不能永远挂在看板上：超过这个天数仍没放罐的不再展示
MAX_ACTIVE = timedelta(days=60)

# 各产品的阶段顺序；批号缺少某一阶段（如他汀直放批没有倒罐）时该阶段不显示
STAGE_ORDER: dict[str, tuple[str, ...]] = {
    "FA": (timeline.SEED, timeline.FERMENT, timeline.DUMP),
    "DR": (timeline.SEED, timeline.FERMENT, timeline.DUMP),
    "MC": (timeline.SEED, timeline.SEED_SECONDARY, timeline.FERMENT, timeline.DUMP),
    "LV": (timeline.SEED, timeline.FERMENT, timeline.TURN, timeline.DUMP),
    "MV": (timeline.SEED, timeline.FERMENT, timeline.TURN, timeline.DUMP),
}
# 两批一组的产品：接种、移种、放罐时刻都相同的批号并成一组（前端合并居中）。
# 他汀是两批并一罐；霉酚酸排产表把 26246/47 这类复合批号写在同一列、共用种子罐
PAIRED_PRODUCTS = frozenset(board._STATIN_KEYWORD) | {"MC"}


def supports(product_code: str) -> bool:
    return product_code in STAGE_ORDER


@dataclass(frozen=True)
class _Stage:
    """一个批号的某个阶段：排产安排 + 生效时刻。"""

    stage: str
    event: PlannedEvent
    actual_at: datetime | None

    @property
    def at(self) -> datetime:
        """生效时刻：实际值已到用实际值，否则排产值。"""
        return self.actual_at or self.event.at

    def payload(self) -> dict[str, Any]:
        """下发给前端；排产表只给日期的按日期下发（不带时刻）。"""
        plan_at = (
            self.event.planned_date.isoformat()
            if self.event.planned_time is None
            else self.event.at.isoformat()
        )
        return {
            "tank_no": self.event.tank_no or None,
            "plan_at": plan_at,
            "actual_at": self.actual_at.isoformat() if self.actual_at else None,
        }


def _index_actuals(
    actuals: Sequence[dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], list[tuple[str, dict[str, Any]]]]:
    """实际记录索引：(按批号原样, 复合批号记录)。

    他汀两批一组的移种 / 放罐只录一条复合批号记录（如 MV-26087/088，
    后一个常只写尾号），每个子批都要能对上它。
    """
    exact: dict[str, dict[str, Any]] = {}
    composites: list[tuple[str, dict[str, Any]]] = []
    for actual in actuals or []:
        batch_no = str(actual.get("batch_no") or "").strip()
        if not batch_no:
            continue
        exact[batch_no] = actual
        if len(timeline.BATCH_SPLIT_RE.split(batch_no)) > 1:
            composites.append((batch_no, actual))
    return exact, composites


def _actual_record(
    batch_no: str,
    exact: dict[str, dict[str, Any]],
    composites: list[tuple[str, dict[str, Any]]],
) -> dict[str, Any]:
    """该批的实际记录：先按批号原样找，再找包含它的复合批号记录。"""
    found = exact.get(batch_no)
    if found is not None:
        return found
    for pattern, actual in composites:
        if timeline.batch_matches(pattern, batch_no):
            return actual
    return {}


def _reached(value: Any, now: datetime) -> datetime | None:
    """实际时刻解析；没录或还没到的时间点不算数（维持排产推演）。"""
    parsed = board._parse_board_time(value)
    return parsed if parsed is not None and parsed <= now else None


def _hours_between(start: datetime, end: datetime) -> float:
    return round((end - start).total_seconds() / 3600, 1)


def build_batch_rows(
    *,
    product_code: str,
    events: Sequence[PlannedEvent],
    actuals: Sequence[dict[str, Any]],
    anomalies: Sequence[ScheduleAnomalyRecord],
    maintenance: Sequence[dict[str, Any]],
    tanks: Sequence[dict[str, Any]],
    now: datetime,
) -> list[dict[str, Any]]:
    """组装待接种和在途批次行（按接种 / 进罐时间先后）；产品没有批次时间线时返回空。"""
    order = STAGE_ORDER.get(product_code)
    if not order or not events:
        return []
    grouped = timeline.group_by_batch(events)
    batch_nos = sorted({batch_no for _, batch_no in grouped})
    exact, composites = _index_actuals(actuals)
    maint_by_tank = {item["tank_no"]: item for item in maintenance}
    tank_rows = {row["tank_no"]: row for row in tanks}

    rows: list[dict[str, Any]] = []
    for batch_no in batch_nos:
        actual = _actual_record(batch_no, exact, composites)
        stages: dict[str, _Stage] = {}
        for stage in order:
            event = grouped.get((stage, batch_no))
            if event is None:
                continue
            actual_at = None
            if stage == timeline.FERMENT:
                actual_at = _reached(actual.get("inoculated_at"), now)
            elif stage == timeline.DUMP:
                actual_at = _reached(actual.get("dumped_at"), now)
            stages[stage] = _Stage(stage, event, actual_at)
        if timeline.FERMENT not in stages and timeline.SEED not in stages:
            continue
        dump = stages.get(timeline.DUMP)
        if dump is not None:
            window = DAY_WINDOW if dump.event.planned_time is None else DUMP_WINDOW
            if dump.at + window <= now:
                continue  # 放罐窗口已结束：不在途
        points = sorted(
            (item for stage, item in stages.items() if stage != timeline.DUMP),
            key=lambda item: item.at,
        )
        start = points[0]
        if start.at - now > PREVIEW_WINDOW or now - start.at > MAX_ACTIVE:
            continue  # 尚未进入预告时间，或排产长期没更新的遗留批
        current: str | None = None
        for item in points:
            if item.at <= now:
                current = item.stage
        if dump is not None and dump.at <= now:
            current = timeline.DUMP
        ferment = stages.get(timeline.FERMENT)
        # 计划总周期：排产进发酵罐到排产放罐
        cycle = (
            _hours_between(ferment.event.at, dump.event.at)
            if ferment is not None and dump is not None
            else None
        )
        # 已培养时长：在本罐培养了多久——发酵阶段（含倒罐后）从进发酵罐起算，与罐
        # 状态表同口径；种子阶段从进当前种子罐起算。实际已放罐的冻结在实际放罐时刻
        since: datetime | None = None
        if ferment is not None and ferment.at <= now:
            since = ferment.at
        elif current is not None and current in (
            timeline.SEED,
            timeline.SEED_SECONDARY,
        ):
            since = stages[current].at
        cultured: float | None = None
        if since is not None:
            end = now
            if dump is not None and dump.actual_at is not None:
                end = min(now, dump.actual_at)
            cultured = _hours_between(since, end)

        matched = sorted(
            (
                record
                for record in anomalies
                if record.voided_at is None
                and record.batch_no
                and timeline.batch_matches(record.batch_no, batch_no)
                and abs((record.event_date - start.at.date()).days) <= MAX_ACTIVE.days
            ),
            key=lambda record: (record.event_date, record.anomaly_type),
            reverse=True,
        )
        abandoned = [r for r in matched if r.anomaly_type == ABANDONED]
        is_abandoned = bool(abandoned)
        turn = stages.get(timeline.TURN)
        # 批次现在所在的罐（检修操作对着它）：放罐阶段在放罐罐，倒罐后在
        # 倒罐目的罐（如 301A），其余在排产的发酵罐
        if ferment is None:
            located, ferment_row, located_row = "", None, None
        else:
            ferment_row = tank_rows.get(ferment.event.tank_no)
            if current == timeline.DUMP and dump is not None and dump.event.tank_no:
                located = dump.event.tank_no
            elif turn is not None and turn.at <= now:
                located = turn.event.tank_no
            else:
                located = ferment.event.tank_no
            located_row = tank_rows.get(located)
        maint = maint_by_tank.get(located)
        in_maintenance = (
            located_row is not None and located_row["status"] == "maintenance"
        )
        # 确认移种：已在发酵罐（未倒罐、未放罐），或排产移种日就在今天（提前移种）
        can_confirm = (
            ferment is not None
            and not is_abandoned
            and bool(ferment.event.tank_no)
            and (
                current == timeline.FERMENT
                or (ferment.at > now and ferment.event.planned_date == now.date())
            )
        )
        # 两批一组按复合批号提交一条实际记录（与罐状态的确认移种同一口径）
        confirm_batch_no = batch_no
        if ferment_row is not None and batch_no in (ferment_row.get("batch_nos") or []):
            confirm_batch_no = ferment_row.get("composite_batch_no") or batch_no
        rows.append(
            {
                "batch_no": batch_no,
                "group_id": None,
                "steps": [stage for stage in order if stage in stages],
                # None 表示还没开始，前端展示“待接种”
                "stage": current,
                "abandoned": is_abandoned,
                "abandon_reason": abandoned[0].reason if abandoned else None,
                "anomalies": [
                    {
                        "anomaly_type": record.anomaly_type,
                        "type_label": schedule_anomaly_service.ANOMALY_TYPE_LABELS.get(
                            record.anomaly_type, record.anomaly_type
                        ),
                        "reason": record.reason,
                    }
                    for record in matched
                    if record.anomaly_type != ABANDONED
                ][:2],
                "seed": stages[timeline.SEED].payload()
                if timeline.SEED in stages
                else None,
                "seed2": stages[timeline.SEED_SECONDARY].payload()
                if timeline.SEED_SECONDARY in stages
                else None,
                "ferment": ferment.payload() if ferment is not None else None,
                "turn": turn.payload() if turn is not None else None,
                "dump": dump.payload() if dump is not None else None,
                "cultured_hours": cultured,
                "cycle_hours": cycle,
                "start_at": start.at.isoformat(),
                # 批次现在所在罐检修复中（人工标注优先于排产推演）
                "maintenance": (
                    {
                        "tank_no": located,
                        "note": board.maintenance_note(maint),
                    }
                    if located and maint
                    else None
                ),
                # 检修操作的对象罐及其罐状态行
                "action_tank_no": located or None,
                "tank": located_row,
                # 操作按钮是否可用：前端只按权限和是否当前周期再收一道
                "confirm_batch_no": confirm_batch_no if can_confirm else None,
                "actions": {
                    "confirm_inoculation": can_confirm,
                    "mark_maintenance": bool(located)
                    and not is_abandoned
                    and not in_maintenance,
                    "release_maintenance": in_maintenance,
                },
            }
        )

    rows.sort(key=lambda row: (row["start_at"], row["batch_no"]))
    _mark_pairs(rows, product_code)
    for row in rows:
        row.pop("start_at")
    return rows


def _mark_pairs(rows: list[dict[str, Any]], product_code: str) -> None:
    """两批一组：接种、移种、放罐的排产时刻都相同的相邻批号记成一组。"""
    if product_code not in PAIRED_PRODUCTS:
        return
    seen: dict[tuple[Any, ...], str] = {}
    members: dict[str, list[int]] = {}
    for index, row in enumerate(rows):
        key = (
            (row["seed"] or {}).get("plan_at"),
            (row["ferment"] or {}).get("plan_at"),
            (row["dump"] or {}).get("plan_at"),
        )
        if key[1] is None:
            continue
        group = seen.setdefault(key, f"g{len(seen)}")
        row["group_id"] = group
        members.setdefault(group, []).append(index)
    # 只有一批的组不算组（直放批等）
    for row in rows:
        group = row["group_id"]
        if group is not None and len(members[group]) < 2:
            row["group_id"] = None
