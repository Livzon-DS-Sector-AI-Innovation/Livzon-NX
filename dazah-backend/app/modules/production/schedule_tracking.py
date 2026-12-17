"""按批次归集排产、实际记录、换表和异常，供页面与导出共用。"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import date
from typing import Any

from app.modules.production.fermentation_batch_actual_models import (
    FermentationBatchActual,
)
from app.modules.production.fermentation_board_service import (
    _dr_split_batch as batch_members,
)
from app.modules.production.schedule_planned_events import (
    DUMP,
    FERMENT,
    SEED,
    SEED_SECONDARY,
    STAGE_LABELS,
    TURN,
    PlannedEvent,
    batch_matches,
)


def build_tracking(
    days: list[dict[str, Any]],
    plan: Sequence[PlannedEvent],
    actuals: dict[str, FermentationBatchActual],
    *,
    date_from: date,
    date_to: date,
    details: dict[str, dict[str, Any]] | None = None,
    all_dates: bool = False,
) -> list[dict[str, Any]]:
    details = details or {}
    by_date = {day["date"]: day for day in days}
    for day in days:
        day["actuals"] = []
    owners = {
        member: batch for batch in sorted(actuals) for member in batch_members(batch)
    }
    owners.update({batch: batch for batch in actuals})
    rows: dict[str, dict[str, Any]] = {}
    known = {event.batch_no for event in plan} | set(owners)
    known.update(c["batch_no"] for day in days for c in day["changes"])

    def row(batch: str) -> dict[str, Any]:
        key = owners.get(batch, batch)
        if key not in rows:
            rows[key] = dict(
                batch_no=key,
                members=[m for m in batch_members(key) if owners.get(m, key) == key]
                or [key],
                events=[],
                changes=[],
                anomalies=[],
                missing=[],
                inoculated_at=None,
                dumped_at=None,
                yield_kg=None,
            )
        return rows[key]

    for event in plan:
        if date_from <= event.planned_date <= date_to:
            row(event.batch_no)
    for batch, actual in actuals.items():
        dumped = actual.dumped_at or actual.dump_date
        entry = actual.inoculated_at or details.get(batch, {}).get("entry_date")
        if details.get(batch, {}).get("source_date") in by_date:
            row(batch)
        if all_dates and (batch in details or actual.yield_kg is not None):
            row(batch)
        for stage, at in (("ferment", entry), ("dump", dumped)):
            if at is None:
                continue
            actual_day = by_date.get(at.isoformat()[:10])
            if actual_day is not None:
                row(batch)
                actual_day["actuals"].append(
                    dict(
                        batch_no=batch,
                        stage=stage,
                        at=at.isoformat(),
                        yield_kg=actual.yield_kg if stage == "dump" else None,
                    )
                )
                if actual_day["status"] == "blank":
                    actual_day.update(status="normal", status_label="正常")
    for day in days:
        for change in day["changes"]:
            row(change["batch_no"])["changes"].append(change)
        for anomaly in day["anomalies"]:
            number = anomaly["batch_no"]
            if not number:
                continue
            if number not in known:
                matches = {owners.get(k, k) for k in known if batch_matches(number, k)}
                if len(matches) == 1:
                    number = matches.pop()
            row(number)["anomalies"].append(anomaly)
    # 日期范围决定展示哪些批次；入选批次的种子、发酵、放罐按完整计划展示。
    seen: set[PlannedEvent] = set()
    for event in sorted(plan, key=lambda e: (e.at, e.batch_no, e.stage)):
        target = rows.get(owners.get(event.batch_no, event.batch_no))
        if target is None or event in seen:
            continue
        seen.add(event)
        target["events"].append(
            dict(
                stage=event.stage,
                stage_label=STAGE_LABELS[event.stage],
                batch_no=event.batch_no,
                tank_no=event.tank_no or None,
                date=event.planned_date.isoformat(),
                planned_time=event.planned_time.strftime("%H:%M")
                if event.planned_time
                else None,
            )
        )
    for key, target in rows.items():
        linked = actuals.get(key)
        if linked:
            dumped = linked.dumped_at or linked.dump_date
            target.update(
                inoculated_at=linked.inoculated_at.isoformat()
                if linked.inoculated_at
                else None,
                dumped_at=dumped.isoformat() if dumped else None,
                yield_kg=linked.yield_kg,
            )
        info = details.get(key, {})
        target.update({k: v for k, v in info.items() if k != "entry_date"})
        if not target["inoculated_at"] and info.get("entry_date"):
            target["inoculated_at"] = info["entry_date"].isoformat()
        if linked and not info and (linked.yield_kg is not None or target["dumped_at"]):
            target["yield_source"] = "平台登记"
        if target.get("review_reason"):
            target["data_status"] = "待核对"
        elif target["dumped_at"] and target["yield_kg"] is None:
            target["data_status"] = "产量缺失"
        elif target["yield_kg"] is not None and not target["dumped_at"]:
            target.update(data_status="待核对", review_reason="缺少实际放罐日期")
        elif not linked or not (target["dumped_at"] or target["inoculated_at"]):
            target["data_status"] = "待录入"
        else:
            target["data_status"] = "已关联" if target["events"] else "仅有实绩"
    return sorted(rows.values(), key=lambda r: r["batch_no"])


def pending_change(change: dict[str, Any]) -> bool:
    return not (change["explained"] or change["restored"] or change.get("dismissed"))


def filter_tracking(
    summary: dict[str, Any],
    missing: Sequence[dict[str, Any]],
    *,
    batch_no: str,
    tank_no: str = "",
    seed_tank_no: str = "",
    ferment_tank_no: str = "",
    only_pending: bool,
    hide_blank: bool,
    data_status: str = "",
) -> None:
    query = batch_no.strip().casefold()
    filters = [
        (value.strip().casefold(), stages)
        for value, stages in (
            (tank_no, frozenset[str]()),
            (seed_tank_no, frozenset((SEED, SEED_SECONDARY))),
            (ferment_tank_no, frozenset((FERMENT, TURN, DUMP))),
        )
        if value.strip()
    ]
    by_member = {
        member: row
        for row in summary["batches"]
        for member in [row["batch_no"], *row["members"]]
    }
    missing_by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in missing:
        if by_member.get(item["batch_no"], {}).get("inoculated_at"):
            continue
        if summary["date_from"] <= item["event_date"] <= summary["date_to"]:
            target = by_member.get(item["batch_no"])
            if target is not None:
                target["missing"].append(item)
            missing_by_day[item["event_date"]].append(item)

    def matches_batch(number: str | None) -> bool:
        if not query:
            return True
        if not number:
            return False
        batch = by_member.get(number)
        return any(
            query in name.casefold()
            for name in ([batch["batch_no"], *batch["members"]] if batch else [number])
        )

    for batch in summary["batches"]:
        for anomaly in batch["anomalies"]:
            if anomaly["batch_no"]:
                by_member.setdefault(anomaly["batch_no"], batch)

    matched_numbers: set[str] = set()
    known_stages: dict[str, set[str]] = defaultdict(set)
    if filters:
        # 异常允许只填罐号。仅在已有记录能确定罐的类别时将其归入分类筛选。
        for row in summary["batches"]:
            for tank_no in row.get("actual_tanks") or []:
                known_stages[tank_no.strip().casefold()].add(FERMENT)
            for field in ("events", "changes", "missing", "anomalies"):
                for item in row[field]:
                    stage = FERMENT if field == "missing" else item.get("stage")
                    if stage:
                        for key in ("tank_no", "new_tank_no"):
                            if item.get(key):
                                known_stages[item[key].strip().casefold()].add(stage)

    def tank_matches(item: dict[str, Any], tank: str, stages: frozenset[str]) -> bool:
        if not any(
            (item.get(k) or "").strip().casefold() == tank
            for k in ("tank_no", "new_tank_no")
        ):
            return False
        if not stages or item.get("stage") in stages:
            return True
        return (
            not item.get("stage")
            and bool(known_stages[tank])
            and known_stages[tank] <= stages
        )

    if filters:
        for row in summary["batches"]:
            records = [
                *row["events"],
                *(
                    {"batch_no": row["batch_no"], "stage": FERMENT, "tank_no": t}
                    for t in row.get("actual_tanks", [])
                ),
                *row["changes"],
                *row["anomalies"],
                *({**item, "stage": FERMENT} for item in row["missing"]),
            ]
            members = set(row["members"])
            for tank, stages in filters:
                hits = {
                    item["batch_no"]
                    for item in records
                    if tank_matches(item, tank, stages)
                }
                if row["batch_no"] in hits:
                    continue
                aliases = hits.difference(row["members"])
                members = {
                    m
                    for m in members
                    if m in hits or any(batch_matches(a, m) for a in aliases)
                }
            # 合录产量属于组合批，具体工段和罐号仍按子批匹配。
            if query and query != row["batch_no"].casefold():
                members = {n for n in members if query in n.casefold()}
            if not members:
                continue
            aliases = {
                item["batch_no"]
                for item in row["anomalies"]
                if item["batch_no"]
                and any(batch_matches(item["batch_no"], m) for m in members)
            }
            members.update(aliases)
            members.add(row["batch_no"])
            matched_numbers.update(members)
            if len(row["members"]) > 1:
                for field in ("events", "changes", "anomalies", "missing"):
                    row[field] = [
                        item for item in row[field] if item["batch_no"] in members
                    ]

    def matches(number: str | None) -> bool:
        if data_status and (
            not number or by_member.get(number, {}).get("data_status") != data_status
        ):
            return False
        if not matches_batch(number):
            return False
        return not filters or number in matched_numbers

    summary["batches"] = [
        r
        for r in summary["batches"]
        if matches(r["batch_no"])
        and (not only_pending or r["missing"] or any(map(pending_change, r["changes"])))
    ]
    days = []
    for day in summary["days"]:
        day["missing"] = missing_by_day[day["date"]]
        if query or filters or data_status:
            for key in ("events", "changes", "anomalies", "actuals", "missing"):
                day[key] = [
                    item
                    for item in day[key]
                    if matches(item["batch_no"])
                    or (
                        filters
                        and not data_status
                        and not query
                        and not item["batch_no"]
                        and all(
                            tank_matches(item, tank, stages) for tank, stages in filters
                        )
                    )
                ]
            if not any(
                day[key]
                for key in ("events", "changes", "anomalies", "actuals", "missing")
            ):
                continue
            changes = day["changes"]
            if any(map(pending_change, changes)):
                day.update(status="pending", status_label="待补录")
            elif any(not c.get("dismissed") for c in changes):
                day.update(status="explained", status_label="已说明")
            elif day["anomalies"]:
                day.update(status="registered", status_label="已登记")
            else:
                day.update(status="normal", status_label="正常")
        if only_pending and day["status"] != "pending" and not day["missing"]:
            continue
        if hide_blank and day["status"] == "blank" and not day["missing"]:
            continue
        days.append(day)
    summary["days"] = days
    if "summary" in summary:
        counts = dict.fromkeys(summary["summary"]["status_counts"], 0)
        for day in days:
            counts[day["status"]] += 1
        summary["summary"].update(
            status_counts=counts,
            pending_days=sum(
                1 for day in days if day["status"] == "pending" or day["missing"]
            ),
            change_count=sum(len(day["changes"]) for day in days),
            anomaly_count=sum(len(day["anomalies"]) for day in days),
        )
