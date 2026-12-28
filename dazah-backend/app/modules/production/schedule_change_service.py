"""排产变动记录：换表时比对新旧存档的安排并落库。

排产表每上传 / 同步一次就生成一份新存档。这里把新旧存档各自翻译成
安排事件（见 schedule_planned_events），按「阶段 + 批号」逐项比对：

- 旧版有、新版没有 → 减批（removed）
- 两版都有但日期 / 时刻 / 罐号不同 → 调整（moved）
- 旧版没有、新版有 → 加批（added）

只在新旧两版都覆盖的日期范围内比对：新表整块换月、补了下个月排产
属于正常滚动，不算变动。比对只记事实，不改排产、不判断原因；原因由
人工在异常记录里登记，按日期汇总时两者对上即算"已说明"。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production.fermentation_board_service import matches_statin_product
from app.modules.production.schedule_change_models import ScheduleChangeEvent
from app.modules.production.schedule_excel_models import ScheduleExcelArchive
from app.modules.production.schedule_planned_events import (
    DUMP,
    STAGE_LABELS,
    TURN,
    PlannedEvent,
    ProductPlan,
    group_by_batch,
    planned_events,
)
from app.platform.identity.models import User

REMOVED = "removed"
ADDED = "added"
MOVED = "moved"
CHANGE_KINDS = frozenset({REMOVED, ADDED, MOVED})


def change_label(kind: str, stage: str) -> str:
    """变动类型的说法：进罐类用减批 / 加批，放罐、倒罐单独说。"""
    if kind == MOVED:
        return "调整"
    if stage == DUMP:
        return "取消放罐" if kind == REMOVED else "新增放罐"
    if stage == TURN:
        return "取消倒罐" if kind == REMOVED else "新增倒罐"
    return "减批" if kind == REMOVED else "加批"


@dataclass(frozen=True)
class PlanChange:
    """一处安排变动；event_date 取受影响的那一天（调整取原安排日）。"""

    kind: str
    stage: str
    batch_no: str
    event_date: date
    tank_no: str | None
    new_tank_no: str | None = None
    old_at: datetime | None = None
    new_at: datetime | None = None

    @property
    def label(self) -> str:
        return change_label(self.kind, self.stage)

    @property
    def stage_label(self) -> str:
        return STAGE_LABELS.get(self.stage, self.stage)


def diff_plans(old: ProductPlan, new: ProductPlan) -> list[PlanChange]:
    """逐项比对新旧安排；同批号同阶段取最早的一次，避免跨块重复误报。"""
    old_by = group_by_batch(old.events)
    new_by = group_by_batch(new.events)
    changes: list[PlanChange] = []
    for key, before in old_by.items():
        if before.planned_date not in new.covered_dates:
            # 新表已不覆盖这一天（整块换掉），不算变动
            continue
        after = new_by.get(key)
        if after is None:
            changes.append(
                PlanChange(
                    REMOVED,
                    before.stage,
                    before.batch_no,
                    before.planned_date,
                    before.tank_no or None,
                    None,
                    before.at,
                    None,
                )
            )
        elif after.at != before.at or after.tank_no != before.tank_no:
            changes.append(
                PlanChange(
                    MOVED,
                    before.stage,
                    before.batch_no,
                    before.planned_date,
                    before.tank_no or None,
                    after.tank_no or None,
                    before.at,
                    after.at,
                )
            )
    for key, after in new_by.items():
        if key in old_by or after.planned_date not in old.covered_dates:
            # 已在上面比对；或新表新增覆盖的日期（补了下个月），不算变动
            continue
        changes.append(
            PlanChange(
                ADDED,
                after.stage,
                after.batch_no,
                after.planned_date,
                after.tank_no or None,
                None,
                None,
                after.at,
            )
        )
    return sorted(
        changes, key=lambda change: (change.event_date, change.stage, change.batch_no)
    )


def diff_archive_rows(
    *, product_code: str, old_rows: list[list[Any]], new_rows: list[list[Any]]
) -> list[PlanChange]:
    """直接用新旧存档的行比对（存档时调用）。"""
    return diff_plans(
        planned_events(product_code, old_rows),
        planned_events(product_code, new_rows),
    )


async def save_plan_changes(
    session: AsyncSession,
    changes: list[PlanChange],
    *,
    product_code: str,
    source_archive_id: uuid.UUID,
    recorded_by: uuid.UUID | None,
) -> None:
    """把一次换表产生的变动写入变动记录。"""
    session.add_all(
        [
            ScheduleChangeEvent(
                product_code=product_code,
                event_date=change.event_date,
                stage=change.stage,
                batch_no=change.batch_no,
                tank_no=change.tank_no,
                change_kind=change.kind,
                new_tank_no=change.new_tank_no,
                old_at=change.old_at,
                new_at=change.new_at,
                source_archive_id=source_archive_id,
                created_by=recorded_by,
            )
            for change in changes
        ]
    )
    await session.flush()


@dataclass(frozen=True)
class ChangeRow:
    """一条变动记录及其产生时间（存档时间）、换表人姓名。"""

    event: ScheduleChangeEvent
    recorded_at: datetime | None
    recorded_by_name: str | None


def _change_query(
    *, product_code: str, date_from: date, date_to: date
) -> Select[tuple[ScheduleChangeEvent, datetime, str]]:
    return (
        select(
            ScheduleChangeEvent,
            ScheduleExcelArchive.created_at.label("recorded_at"),
            User.name.label("recorded_by_name"),
        )
        .join(
            ScheduleExcelArchive,
            ScheduleExcelArchive.id == ScheduleChangeEvent.source_archive_id,
        )
        .outerjoin(User, User.id == ScheduleExcelArchive.created_by)
        .where(
            ScheduleChangeEvent.is_deleted.is_(False),
            ScheduleChangeEvent.product_code == product_code,
            ScheduleChangeEvent.event_date >= date_from,
            ScheduleChangeEvent.event_date <= date_to,
        )
        .order_by(
            ScheduleChangeEvent.event_date,
            ScheduleExcelArchive.created_at,
            ScheduleChangeEvent.created_at,
            ScheduleChangeEvent.stage,
            ScheduleChangeEvent.batch_no,
        )
    )


async def list_changes(
    session: AsyncSession,
    *,
    product_code: str,
    date_from: date,
    date_to: date,
) -> list[ChangeRow]:
    """某产品一段日期内的全部变动，按发生日期、产生时间先后排列。"""
    rows = (
        await session.execute(
            _change_query(
                product_code=product_code, date_from=date_from, date_to=date_to
            )
        )
    ).all()
    # 老存档可能把同表另一产品的排产变动记在当前产品下。
    return [
        ChangeRow(event, recorded_at, name)
        for event, recorded_at, name in rows
        if matches_statin_product(product_code, event.batch_no)
    ]


def to_plan_change(event: ScheduleChangeEvent) -> PlanChange:
    """变动记录 → 比对用的变动结构（汇总与判定"已说明"时复用同一套说法）。"""
    return PlanChange(
        event.change_kind,
        event.stage,
        event.batch_no,
        event.event_date,
        event.tank_no,
        event.new_tank_no,
        event.old_at,
        event.new_at,
    )


def serialize_change(change: PlanChange, *, explained: bool = False) -> dict[str, Any]:
    return {
        "event_date": change.event_date.isoformat(),
        "stage": change.stage,
        "stage_label": change.stage_label,
        "batch_no": change.batch_no,
        "tank_no": change.tank_no,
        "change_kind": change.kind,
        "change_label": change.label,
        "new_tank_no": change.new_tank_no,
        "old_at": change.old_at.isoformat() if change.old_at else None,
        "new_at": change.new_at.isoformat() if change.new_at else None,
        "explained": explained,
    }


def event_change_key(event: PlannedEvent) -> tuple[str, str]:
    """安排事件与变动记录共用的匹配键：阶段 + 批号。"""
    return (event.stage, event.batch_no)
