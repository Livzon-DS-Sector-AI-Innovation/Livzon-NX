"""填报卡的排产口径。时刻统一为北京时间，不根据表格顺序解决冲突。"""

from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from typing import Any

from app.modules.production import fermentation_board_service as board
from app.modules.production import schedule_planned_events as plan
from app.modules.production.yield_group import Delivery, GroupState, Product

VALIDITY = timedelta(days=7)


@dataclass
class Plans:
    times: dict[str, datetime] = field(default_factory=dict)
    tanks: dict[str, str] = field(default_factory=dict)
    defaults: set[str] = field(default_factory=set)
    conflicts: set[str] = field(default_factory=set)
    untimed: set[str] = field(default_factory=set)
    abandoned: set[str] = field(default_factory=set)
    blocked: bool = False
    recorded: dict[str, float] = field(default_factory=dict)
    actual_times: dict[str, datetime] = field(default_factory=dict)
    dates: dict[str, datetime] = field(default_factory=dict)


def collect(
    product: Product, rows: list[list[Any]], state: GroupState, abandoned: list[str]
) -> Plans:
    info = Plans()
    default = (
        time.fromisoformat(state.config.default_time)
        if state.config.default_time
        else None
    )
    composites = board.composite_batch_numbers(rows, product)
    for event in plan.planned_dumps(product, rows):
        number = event.batch_no
        if (
            not number
            or len(number) > 64
            or (product in ("LV", "MV") and not number.startswith(product + "-"))
        ):
            continue
        batch = composites.get(number, number)
        if len(batch) > 64:
            continue
        day = datetime.combine(event.planned_date, time.min)
        info.dates[batch] = min(info.dates.get(batch, day), day)
        if any(plan.batch_matches(p, number) for p in abandoned):
            info.abandoned.add(batch)
        if event.tank_no:
            info.tanks[batch] = "、".join(
                dict.fromkeys(
                    [
                        *filter(None, info.tanks.get(batch, "").split("、")),
                        event.tank_no,
                    ]
                )
            )
        at = event.planned_time or default
        if not at:
            info.untimed.add(batch)
            continue
        if not event.planned_time:
            info.defaults.add(batch)
        planned = datetime.combine(event.planned_date, at)
        previous = info.times.get(batch)
        if previous and previous != planned:
            info.conflicts.add(batch)
        info.times[batch] = min(previous, planned) if previous else planned
    return info


def deadline(item: Delivery) -> datetime:
    return item.manual_until or item.planned_at + VALIDITY


def send_at(state: GroupState, planned: datetime) -> datetime:
    return (
        datetime.combine(planned.date(), time.fromisoformat(state.push_time))
        if state.push_time
        else planned
    )


def eligible(state: GroupState, now: datetime, info: Plans) -> dict[str, datetime]:
    sent = {
        (d.batch, d.planned_at)
        for d in state.deliveries.values()
        if d.message_id and not d.closed and now <= deadline(d)
    }
    return {
        b: t
        for b, t in info.times.items()
        if not info.blocked
        and b not in info.abandoned | info.conflicts | info.untimed
        and b not in info.recorded
        and t.date() <= now.date()
        and (
            (b, t) in sent
            or (
                state.auto_send
                and now <= t + VALIDITY
                and state.enabled_at <= send_at(state, t) <= now
            )
        )
    }


def reminder_level(product: Product, batch: str, info: Plans, now: datetime) -> int:
    planned = info.times[batch]
    # 保持看板的放罐窗口，只有日期的多拉菌素使用配置时刻。跨月不清空。
    start = info.actual_times.get(batch) or (
        planned if product == "DR" else planned + board.DUMP_WINDOW
    )
    for hours in (board.YIELD_ENTRY_WARN_HOURS, board.YIELD_ENTRY_GRACE_HOURS):
        if now - start > timedelta(hours=hours):
            return hours
    return 0
