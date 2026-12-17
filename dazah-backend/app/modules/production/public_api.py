"""Public production lookups for downtime and governance."""

import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production.daily_report_service import WORKSHOPS
from app.modules.production.fa450_feishu import (
    Fa450SourceRow,
    normalize_batch,
    read_snapshot,
)
from app.modules.production.fermentation_board_service import _dr_split_batch
from app.modules.production.lv_reporting import _date
from app.modules.production.metrics import plan_history
from app.modules.production.mv_workbook import MV_WORKBOOK
from app.modules.production.overview_visibility import PRODUCT_NAMES
from app.modules.production.production_stage_access import overview_product_stages
from app.modules.production.schedule_anomaly_api import (
    ScheduleTrackingBatch,
    ScheduleTrackingStep,
)
from app.modules.production.schedule_daily_service import build_daily_summary
from app.platform.identity.models import User
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.schemas import EffectivePageGrantOut
from app.shared.metric_history import QualitySummary

SHANGHAI = ZoneInfo("Asia/Shanghai")


class BatchCandidate(BaseModel):
    product: str
    batch_no: str
    match: Literal["actual", "review"]
    started_at: str | None
    ended_at: str | None


def products_with_history_grant(
    grants: list[EffectivePageGrantOut], *, write: bool = False, export: bool = False
) -> set[str]:
    grant = next((g for g in grants if g.page_key == "production:anomalies"), None)
    if grant is None:
        return set()
    sources = grant.role_sources if grant.source == "role" else [grant]
    permission = "operate" if write or export else "query"
    return {
        product
        for product in WORKSHOPS
        if overview_product_stages(grants, product)[0]
        and any(
            permission in source.permissions
            and (not export or "sensitive_export" in source.sensitive_actions)
            and (source.visible_sections is None or product in source.visible_sections)
            for source in sources
        )
    }


async def visible_batch_products(
    db: AsyncSession, user: User, *, write: bool = False, export: bool = False
) -> set[str]:
    if user.role == "admin":
        return set(WORKSHOPS)
    grants = await PagePermissionService().effective_grants(db, user=user)
    return products_with_history_grant(grants, write=write, export=export)


def batch_time(raw: str | None) -> datetime | None:
    if not raw or len(raw) <= 10:
        return None
    value = datetime.fromisoformat(raw)
    return value if value.tzinfo else value.replace(tzinfo=SHANGHAI)


def batch_member_numbers(batch: str) -> set[str]:
    return {normalize_batch(value) for value in _dr_split_batch(batch) if value}


def find_batch_record(
    batches: list[ScheduleTrackingBatch], batch: str
) -> ScheduleTrackingBatch | None:
    exact = next((row for row in batches if row.batch_no == batch), None)
    if exact is not None:
        return exact
    enclosing = [row for row in batches if batch in row.members]
    if len(enclosing) != 1:
        return None
    parent = enclosing[0]
    return ScheduleTrackingBatch(
        batch_no=batch,
        members=[batch],
        events=[step for step in parent.events if step.batch_no == batch],
        changes=[change for change in parent.changes if change.batch_no == batch],
        anomalies=[entry for entry in parent.anomalies if entry.batch_no == batch],
        missing=[entry for entry in parent.missing if entry.batch_no == batch],
        inoculated_at=None,
        dumped_at=None,
        yield_kg=None,
        review_reason=f"本批实绩与 {parent.batch_no} 合录，请核对完整合录批号",
    )


async def batch_summary(db: AsyncSession, product: str) -> list[ScheduleTrackingBatch]:
    data = await build_daily_summary(
        db,
        product_code=product,
        date_from=None,
        date_to=None,
        today=datetime.now(SHANGHAI).date(),
    )
    batches = [ScheduleTrackingBatch.model_validate(row) for row in data["batches"]]
    if product == "MV" and batches:
        snapshot = await read_snapshot(db, layout=MV_WORKBOOK)
        return attach_mv_workbook_actuals(batches, snapshot.rows)
    return batches


def attach_mv_workbook_actuals(
    batches: list[ScheduleTrackingBatch], rows: list[Fa450SourceRow]
) -> list[ScheduleTrackingBatch]:
    """MV actual fermenter is column U of its original summary sheet."""
    sources: dict[str, list[Fa450SourceRow]] = defaultdict(list)
    for row in rows:
        if row.section == "summary":
            sources[normalize_batch(row.batch)].append(row)
    result = []
    for batch in batches:
        matching = sources.get(normalize_batch(batch.batch_no), [])
        if len(matching) != 1:
            result.append(
                batch
                if not matching
                else batch.model_copy(
                    update={"review_reason": "飞书基础数据存在重复批号"}
                )
            )
            continue
        values = matching[0].values
        tanks = sorted(
            set(re.split(r"[,，、;；/\s]+", normalize_batch(values.get("U", ""))))
            - {"", "-", "—"}
        )
        planned = {
            normalize_batch(step.tank_no)
            for step in batch.events
            if step.stage == "ferment" and step.tank_no
        }
        entry, discharge = _date(values.get("V", "")), _date(values.get("AQ", ""))
        reason = batch.review_reason
        if tanks and planned and set(tanks) - planned:
            reason = "飞书实绩与排产罐号不一致"
        if (
            discharge
            and batch.dumped_at
            and batch.dumped_at[:10] != discharge.isoformat()
        ):
            reason = "飞书实绩与平台放罐日期不一致"
        result.append(
            batch.model_copy(
                update={
                    "actual_tanks": tanks or batch.actual_tanks,
                    "inoculated_at": batch.inoculated_at
                    or (entry.isoformat() if entry else None),
                    "dumped_at": batch.dumped_at
                    or (discharge.isoformat() if discharge else None),
                    "source_date": discharge.isoformat()
                    if discharge
                    else batch.source_date,
                    "review_reason": reason,
                }
            )
        )
    return result


def _planned_overlap(
    row: ScheduleTrackingBatch, keys: set[str], start: datetime, end: datetime
) -> bool:
    # A plan can only suggest a batch for review. A transfer changes the tank
    # for that member alone, even when two members share the same yield.
    members: dict[str, list[ScheduleTrackingStep]] = defaultdict(list)
    for step in row.events:
        if step.stage in {"ferment", "turn", "dump"}:
            members[step.batch_no].append(step)

    def at(step: ScheduleTrackingStep) -> datetime:
        value = step.date + "T" + (step.planned_time or "00:00")
        return datetime.fromisoformat(value).replace(tzinfo=SHANGHAI)

    for steps in members.values():
        steps.sort(key=lambda step: (step.date, step.planned_time or ""))
        for index, entry in enumerate(steps):
            tank = normalize_batch(entry.tank_no or "")
            if entry.stage == "dump" or tank not in keys:
                continue
            left = at(entry)
            if left >= end:
                continue
            # Without a reliable closing step, suggest only the entry day.
            right = left.replace(hour=0, minute=0) + timedelta(days=1)
            if index + 1 < len(steps):
                following = steps[index + 1]
                if following.stage == "turn" or (
                    following.stage == "dump"
                    and normalize_batch(following.tank_no or "") == tank
                ):
                    right = at(following)
                    if not following.planned_time:
                        right += timedelta(days=1)
            if right > left and right > start:
                return True
    return False


async def find_downtime_candidates(
    db: AsyncSession,
    products: set[str],
    workshop: str,
    equipment_keys: set[str],
    start: datetime,
    end: datetime,
) -> list[BatchCandidate]:
    candidates: list[BatchCandidate] = []
    keys = {normalize_batch(key) for key in equipment_keys if key.strip()}
    start_day = start.astimezone(SHANGHAI).date()
    if end <= start:
        return []
    # Recovery is exclusive, including when it falls exactly at local midnight.
    end_day = (end.astimezone(SHANGHAI) - timedelta(microseconds=1)).date()
    for product in sorted(products):
        if WORKSHOPS.get(product) != workshop:
            continue
        # Both endpoints of a long run can fall outside a short search window.
        rows = await batch_summary(db, product)
        for row in rows:
            actual = keys.intersection(
                normalize_batch(t) for t in row.actual_tanks or []
            )
            planned = _planned_overlap(row, keys, start, end)
            if not actual and not planned:
                continue
            left, right = batch_time(row.inoculated_at), batch_time(row.dumped_at)
            # A date-only endpoint can exclude other days, but never proves
            # an overlap on the same day. Keep a bounded window for open runs.
            first = (
                date.fromisoformat(row.inoculated_at[:10])
                if row.inoculated_at
                else None
            )
            last = date.fromisoformat(row.dumped_at[:10]) if row.dumped_at else None
            outside = (
                (left >= end if left else first is not None and first > end_day)
                or (right <= start if right else last is not None and last < start_day)
                or (first is None and (last is None or last > end_day))
                or (
                    last is None
                    and first is not None
                    and start_day - first > timedelta(days=14)
                )
            )
            if outside:
                if not planned:
                    continue
                actual = set()
            # The overall batch timestamps cannot establish which tank was
            # occupied during a stop when the batch ran across several tanks.
            matched = bool(
                actual
                and len(row.actual_tanks or []) == 1
                and not any(step.stage == "turn" for step in row.events)
                and not row.review_reason
                and left
                and right
                and left < right
                and left < end
                and right > start
            )
            candidates.append(
                BatchCandidate(
                    product=product,
                    batch_no=row.batch_no,
                    match="actual" if matched else "review",
                    started_at=row.inoculated_at,
                    ended_at=row.dumped_at,
                )
            )
    return sorted(candidates, key=lambda row: (row.match, row.product, row.batch_no))[
        :100
    ]


def batch_product_name(product: str) -> str:
    return PRODUCT_NAMES.get(product, product)


async def plan_quality(db: AsyncSession, actor: User) -> list[QualitySummary]:
    latest = await plan_history(db, actor).latest("plan")
    return [latest] if latest else []
