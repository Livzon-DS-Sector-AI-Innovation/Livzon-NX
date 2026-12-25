"""Evidence built within one authorized production area."""

import math
import re
from collections import defaultdict
from datetime import date, timedelta, timezone
from statistics import median

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.equipment.public_api import workshop_equipment_dates
from app.modules.production.fermentation_batch_actual_models import (
    FermentationBatchActual as Actual,
)
from app.modules.production.fermentation_board_service import (
    _dr_split_batch,
    load_latest_archive,
)
from app.modules.production.insight_schemas import Observation, Signal, Source
from app.modules.production.insight_scope import FA, Scope
from app.modules.production.schedule_anomaly_models import (
    ScheduleAnomalyRecord as Anomaly,
)
from app.modules.production.schedule_planned_events import (
    FERMENT,
    PlannedEvent,
    planned_dumps,
    planned_events,
)
from app.platform.identity.models import User

BEIJING = timezone(timedelta(hours=8))
BATCH = re.compile(r"FA-?[0-9]{4,10}")
TANK = re.compile(r"[A-Za-z0-9-]{1,16}")


def production_signals(
    actuals: list[Observation], dumps: list[PlannedEvent], today: date
) -> list[Signal]:
    signals: list[Signal] = []
    by_batch: dict[str, list[PlannedEvent]] = defaultdict(list)
    by_tank: dict[str, list[PlannedEvent]] = defaultdict(list)
    for event in sorted(dumps, key=lambda row: (row.at, row.batch_no)):
        by_batch[event.batch_no].append(event)
        if TANK.fullmatch(event.tank_no):
            by_tank[event.tank_no].append(event)
    samples: dict[str, Observation] = {}
    good: list[float] = []
    seen = set()
    for point in actuals:
        seen.add(point.batch)
        seen.update(_dr_split_batch(point.batch))
        baseline = median(good[-10:]) if len(good) >= 5 else None
        if point.kg <= 0 or (
            baseline is not None and not baseline / 2 <= point.kg <= baseline * 2
        ):
            text = f"放罐登记 {point.day}，{point.kg:,.2f} kg"
            facts = [text]
            if baseline is not None:
                facts.append(
                    f"此前 {min(10, len(good))} 批中位数 {baseline:,.2f} kg，"
                    f"偏差 {(point.kg / baseline - 1):+.2%}"
                )
            signals.append(
                Signal(
                    kind="数据核对",
                    target=point.batch,
                    day=point.day,
                    title="核对放罐产量及单位",
                    evidence=facts,
                    points=[point],
                    baseline=baseline,
                )
            )
        else:
            good.append(point.kg)
            samples[point.batch] = point
    cutoff = today - timedelta(days=89)
    for batch, events in by_batch.items():
        if len(events) > 1:
            signals.append(
                Signal(
                    kind="重复排产",
                    target=batch,
                    day=events[-1].planned_date,
                    title=f"同批有 {len(events)} 条放罐安排",
                    evidence=[
                        f"放罐计划 {e.planned_date} "
                        f"{e.tank_no if TANK.fullmatch(e.tank_no) else '罐号待核对'}"
                        for e in events[:10]
                    ],
                )
            )
        elif cutoff <= events[0].planned_date < today and batch not in seen:
            signals.append(
                Signal(
                    kind="产量漏报",
                    target=batch,
                    day=events[0].planned_date,
                    title="已过计划放罐日，尚未见产量",
                    evidence=[
                        f"计划放罐日 {events[0].planned_date}",
                        "未匹配到该批放罐产量，实际放罐情况待核。",
                    ],
                )
            )
    for tank, events in by_tank.items():
        run: list[Observation] = []
        for e in events:
            match = samples.get(e.batch_no)
            if not match or len(by_batch[e.batch_no]) != 1:
                run = []
                continue
            if run and (match.day <= run[-1].day or match.kg >= run[-1].kg):
                run = []
            run.append(match)
            if len(run) >= 4:
                series = run[-4:]
                delta = series[0].kg - series[-1].kg
                signals.append(
                    Signal(
                        kind="产量波动",
                        target=tank,
                        day=match.day,
                        points=series,
                        title=f"单批产量连续下降 3 次，降幅 {delta / series[0].kg:.2%}",
                        evidence=[
                            f"最新排产放罐罐号 {tank}，尚未据此确认实际用罐。",
                            *(f"{p.day} {p.batch} 产量 {p.kg:,.2f} kg" for p in series),
                            f"末批比首批少 {delta:,.2f} kg，差额不能直接认定为损失。",
                        ],
                    )
                )
    return signals


async def equipment_signals(
    db: AsyncSession,
    user: User,
    events: list[PlannedEvent],
    today: date,
    workshop: str = "103",
) -> list[Signal]:
    tanks = {e.tank_no for e in events if TANK.fullmatch(e.tank_no)}
    stops, repairs = await workshop_equipment_dates(
        db, user, workshop, tanks, today - timedelta(days=29)
    )
    out: list[Signal] = []
    for tank, at in stops:
        local = at.astimezone(BEIJING).replace(tzinfo=None)
        for e in events:
            if (
                e.stage == FERMENT
                and e.tank_no == tank
                and today <= e.planned_date
                and e.at >= local
            ):
                out.append(
                    Signal(
                        source="equipment",
                        kind="计划风险",
                        target=tank,
                        day=e.planned_date,
                        title=f"{e.batch_no} 已排产，停机未登记恢复",
                        evidence=[
                            f"{tank} {local:%Y-%m-%d %H:%M} 停机，暂无恢复记录。",
                            f"{e.batch_no} 计划 {e.at:%Y-%m-%d %H:%M} 使用该罐。",
                        ],
                    )
                )
    grouped: dict[str, list[date]] = defaultdict(list)
    for tank, day in repairs:
        if day <= today:
            grouped[tank].append(day)
    for tank, days in grouped.items():
        if len(days) >= 2:
            out.append(
                Signal(
                    source="equipment",
                    kind="检修记录",
                    target=tank,
                    day=days[-1],
                    title=f"排产关联设备近 30 天有 {len(days)} 条检修记录",
                    evidence=[
                        f"检修日期 {', '.join(str(d) for d in days[-10:])}",
                        f"只按 {workshop} 车间设备名称精确匹配，未确认对批次的影响。",
                    ],
                )
            )
    return out


async def collect(
    db: AsyncSession, user: User, sources: list[Source], today: date, scope: Scope = FA
) -> tuple[list[Signal], bool, int]:
    if scope.stage != "fermentation":
        from app.modules.production.insight_sources import other_signals

        return await other_signals(db, scope, today)
    archive = await load_latest_archive(db, scope.product)
    rows = archive.rows if archive else []
    start = today - timedelta(days=89)
    end = today + timedelta(days=14)

    def valid(e: PlannedEvent) -> bool:
        return bool(
            start <= e.planned_date <= end and scope.batch.fullmatch(e.batch_no)
        )

    try:
        dumps = [e for e in planned_dumps(scope.product, rows) if valid(e)]
        events = [
            e
            for e in planned_events(scope.product, rows).events
            if valid(e) and e.stage == FERMENT
        ]
    except (ValueError, IndexError, TypeError, AttributeError, OverflowError):
        dumps, events = [], []
    actual_day = func.coalesce(func.date(Actual.dumped_at), Actual.dump_date)
    result = await db.execute(
        select(Actual.batch_no, actual_day, Actual.yield_kg)
        .where(
            Actual.product_code == scope.product,
            Actual.is_deleted.is_(False),
            actual_day.between(start, today),
            Actual.yield_kg.is_not(None),
        )
        .order_by(actual_day, Actual.batch_no)
        .limit(2000)
    )
    actuals = [
        Observation(batch=batch, day=day, kg=kg)
        for batch, day, kg in result
        if scope.batch.fullmatch(batch) and kg is not None and math.isfinite(kg)
    ]
    signals = production_signals(actuals, dumps, today)
    if "equipment" in sources:
        signals.extend(
            await equipment_signals(db, user, events + dumps, today, scope.workshop)
        )
    if "anomaly" in sources:
        matches = await db.execute(
            select(
                Anomaly.batch_no,
                Anomaly.stage,
                Anomaly.event_date,
                Anomaly.anomaly_type,
            )
            .where(
                Anomaly.product_code == scope.product,
                Anomaly.is_deleted.is_(False),
                Anomaly.voided_at.is_(None),
                Anomaly.event_date.between(start, today),
                Anomaly.stage.in_(["seed", "ferment", "turn", "dump"]),
                Anomaly.batch_no.is_not(None),
            )
            .order_by(Anomaly.event_date.desc(), Anomaly.id)
            .limit(500)
        )
        stages = {"seed": "种子", "ferment": "发酵", "turn": "倒罐", "dump": "放罐"}
        kinds = {
            "delayed": "延后",
            "reduced": "减批",
            "reseeded": "补种",
            "contamination": "染菌",
            "other": "其他",
        }
        for batch, stage, day, kind in matches:
            if batch and stage and scope.batch.fullmatch(batch):
                signals.append(
                    Signal(
                        source="anomaly",
                        kind="异常登记",
                        target=batch,
                        day=day,
                        title=f"{stages[stage]}阶段有异常登记",
                        evidence=[
                            f"{day} {batch} {stages[stage]}阶段"
                            f"登记了{kinds.get(kind, '其他')}异常。"
                        ],
                    )
                )
    return signals, bool(dumps or events), len(actuals)
