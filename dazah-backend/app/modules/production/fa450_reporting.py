"""FA 450 reconciliation. A plan never certifies actual equipment use."""

import re
from collections import defaultdict
from collections.abc import Sequence
from typing import Any

from app.modules.production.fa450_feishu import (
    Fa450SourceRow,
    Fa450WorkbookSnapshot,
    normalize_batch,
)
from app.modules.production.fermentation_batch_actual_models import (
    FermentationBatchActual,
)
from app.modules.production.lv_reporting import _date, _kg
from app.modules.production.schedule_planned_events import DUMP, FERMENT, PlannedEvent


def reconcile_fa450(
    registered: dict[str, FermentationBatchActual],
    events: Sequence[PlannedEvent],
    snapshot: Fa450WorkbookSnapshot,
) -> dict[str, dict[str, Any]]:
    """Compare only registered batches. O is the fermenter lot, AG is not."""
    plans: dict[str, set[str]] = defaultdict(set)
    for event in events:
        if event.stage in (FERMENT, DUMP) and event.tank_no:
            plans[event.batch_no].add(normalize_batch(event.tank_no))
    summaries: dict[str, list[Fa450SourceRow]] = defaultdict(list)
    handoffs: dict[str, list[Fa450SourceRow]] = defaultdict(list)
    aliases: dict[str, set[str]] = defaultdict(set)
    for row in snapshot.rows:
        if row.section == "summary":
            summaries[row.batch].append(row)
            alias = normalize_batch(row.values.get("BE", ""))
            if alias:
                aliases[alias].add(row.batch)
    for row in snapshot.rows:
        if row.section == "handoff":
            keys = aliases.get(row.batch, set())
            target = (
                next(iter(keys))
                if len(keys) == 1 and row.batch not in summaries
                else row.batch
            )
            handoffs[target].append(row)

    reserved = set(snapshot.links.values())
    details: dict[str, dict[str, Any]] = {}
    for number, actual in registered.items():
        key = normalize_batch(number)
        source = snapshot.links.get(key, "" if key in reserved else key)
        matches = summaries.get(source, [])
        if not matches and key not in snapshot.links:
            continue
        cells = matches[0].values if len(matches) == 1 else {}
        lot = normalize_batch(cells.get("O", ""))
        match = re.fullmatch(r"(30[234]A)-[0-9]+", lot) if lot == source else None
        tank = match[1] if match else None
        issues = []
        if not matches:
            issues.append("飞书对照罐批缺失")
        elif len(matches) > 1:
            issues.append("飞书罐批重复")
        elif not tank:
            issues.append("飞书发酵罐号待核对")
        elif plans[number] and plans[number] != {tank}:
            issues.append("罐号不一致")
        raw = cells.get("BC", "").strip()
        amount = _kg(raw)
        if raw and amount is None:
            issues.append("产量格式异常")
        elif (
            amount is not None
            and actual.yield_kg is not None
            and amount != actual.yield_kg
        ):
            issues.append("产量不一致")
        ends = handoffs.get(source, [])
        raw_day = ends[0].values.get("A", "").strip() if len(ends) == 1 else ""
        day = _date(raw_day)
        recorded = actual.dumped_at.date() if actual.dumped_at else actual.dump_date
        if len(ends) > 1:
            issues.append("交接罐批重复")
        elif raw_day and not day:
            issues.append("放罐日期格式异常")
        elif day and recorded and day != recorded:
            issues.append("放罐日期不一致")
        details[number] = {
            "actual_tanks": [tank] if tank else [],
            "source_kg": amount,
            "source_date": day.isoformat() if day else None,
            "entry_date": _date(cells.get("N", "")) if tank and not issues else None,
            "yield_source": "平台登记" if actual.yield_kg is not None else None,
            "review_reason": "、".join(issues) or None,
        }
    return details
