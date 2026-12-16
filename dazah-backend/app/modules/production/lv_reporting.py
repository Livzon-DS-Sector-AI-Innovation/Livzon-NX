"""Read-only reconciliation for history, daily reports and equipment queries."""

import math
import re
import unicodedata
from collections import defaultdict
from collections.abc import Sequence
from datetime import date
from typing import Any

from app.modules.production.fa450_feishu import Fa450SourceRow
from app.modules.production.fermentation_batch_actual_models import (
    FermentationBatchActual,
)
from app.modules.production.fermentation_board_service import _statin_split_batch
from app.modules.production.schedule_planned_events import FERMENT, PlannedEvent


def _date(raw: str) -> date | None:
    match = re.match(
        r"^(20\d\d)[年/.-](\d{1,2})[月/.-](\d{1,2})(?:日|[ T]|$)", raw.strip()
    )
    if not match:
        return None
    try:
        return date(int(match[1]), int(match[2]), int(match[3]))
    except ValueError:
        return None


def _kg(raw: str) -> float | None:
    if not re.fullmatch(r"(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?", raw):
        return None
    number = float(raw.replace(",", ""))
    return number if math.isfinite(number) else None


def reconcile_lv(
    registered: dict[str, FermentationBatchActual],
    events: Sequence[PlannedEvent],
    rows: Sequence[Fa450SourceRow],
) -> tuple[dict[str, FermentationBatchActual], dict[str, dict[str, Any]]]:
    plans: dict[str, set[str]] = defaultdict(set)
    for event in events:
        if event.stage == FERMENT and event.tank_no:
            plans[event.batch_no].add(event.tank_no.strip().upper())
    grouped: dict[str, list[Fa450SourceRow]] = defaultdict(list)
    for row in rows:
        key = unicodedata.normalize("NFKC", row.batch).strip().upper()
        if (
            row.section == "summary"
            and key.startswith("LV-")
            and _statin_split_batch(key)
        ):
            grouped[key].append(row)
    actuals = dict(registered)
    details: dict[str, dict[str, Any]] = {}
    for number, sources in grouped.items():
        manual = registered.get(number)
        kg = manual.yield_kg if manual else None
        dumped = manual.dumped_at if manual else None
        day = dumped.date() if dumped else manual.dump_date if manual else None
        reasons = []
        cells = sources[0].values if len(sources) == 1 else {}
        tanks = sorted(
            set(
                re.split(
                    r"[,，、;；/\s]+",
                    unicodedata.normalize("NFKC", cells.get("V", "")).upper(),
                )
            )
            - {"", "—", "-"}
        )
        planned = set().union(*(plans[n] for n in _statin_split_batch(number)))
        raw = cells.get("BB", "").strip()
        amount = _kg(raw)
        source_date = _date(cells.get("AR", ""))
        if len(sources) != 1:
            reasons.append("飞书批号重复")
        elif not tanks or (planned and not set(tanks) <= planned):
            reasons.append("罐号不一致或缺失")
        matched = not reasons
        if raw and amount is None:
            reasons.append("产量格式异常")
        if amount is not None and kg is not None and kg != amount:
            reasons.append("产量不一致")
        if day and source_date and day != source_date:
            reasons.append("放罐日期不一致")
        if cells.get("AR", "").strip() and source_date is None:
            reasons.append("放罐日期格式异常")
        # Never modify a session-bound record. The overview only reads registered data.
        actuals[number] = FermentationBatchActual(
            batch_no=number,
            product_code="LV",
            inoculated_at=manual.inoculated_at if manual else None,
            dump_date=day or (source_date if matched else None),
            dumped_at=dumped,
            yield_kg=kg if kg is not None else amount if matched else None,
        )
        details[number] = {
            "actual_tanks": tanks,
            "source_kg": amount,
            "source_date": source_date.isoformat() if source_date else None,
            "entry_date": _date(cells.get("W", "")) if matched else None,
            "yield_source": "平台登记"
            if kg is not None
            else "飞书"
            if matched and amount is not None
            else None,
            "review_reason": "、".join(reasons) or None,
        }
    return actuals, details
