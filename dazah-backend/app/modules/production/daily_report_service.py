"""Daily read model and immutable, scope-specific production report versions."""

import hashlib
import json
from datetime import date, datetime
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production import schedule_daily_service, schedule_tracking
from app.modules.production.daily_report_models import DailyReportVersion
from app.modules.production.fermentation_board_service import _dr_split_batch
from app.modules.production.overview_visibility import PRODUCT_NAMES
from app.modules.production.schedule_anomaly_api import (
    ScheduleAnomalyItem,
    ScheduleDailyChange,
    ScheduleTrackingBatch,
)
from app.platform.identity.models import User

# Reporting covers fermentation output only. TY has no configured workshop.
WORKSHOPS = {
    "MC": "101-2",
    "LN": "101-2",
    "DR": "102-1",
    "FA": "103",
    "MV": "103",
    "LV": "103",
    "TY": "未分配",
}


class DailyProduct(BaseModel):
    product: str
    name: str
    workshop: str
    planned: int
    actual: int
    output: float | None
    month_output: float | None
    pending: list[str]
    batches: list[ScheduleTrackingBatch]
    changes: list[ScheduleDailyChange]
    anomalies: list[ScheduleAnomalyItem]


class DailyContent(BaseModel):
    day: date
    items: list[DailyProduct]


class ReportRevision(BaseModel):
    version: int
    author: str
    created_at: datetime
    reason: str
    digest: str


class DailyReport(BaseModel):
    content: DailyContent
    digest: str
    versions: list[ReportRevision]
    version: int | None = None


def _sum(rows: list[ScheduleTrackingBatch]) -> float | None:
    amounts = [r.yield_kg for r in rows if r.yield_kg is not None]
    return round(sum(amounts), 10) if amounts else None


def summarize(product: str, day: date, summary: dict[str, Any]) -> DailyProduct:
    key = day.isoformat()
    current = next((d for d in summary["days"] if d["date"] == key), None)
    changes = current["changes"] if current else []
    anomalies = current["anomalies"] if current else []
    batches = [ScheduleTrackingBatch.model_validate(row) for row in summary["batches"]]
    # A recorded combined weight takes precedence over overlapping child weights.
    covered = {
        child
        for batch in batches
        if "/" in batch.batch_no and batch.yield_kg is not None and batch.dumped_at
        for child in _dr_split_batch(batch.batch_no)
    }
    month = [
        row
        for row in batches
        if row.dumped_at
        and day.replace(day=1).isoformat() <= row.dumped_at[:10] <= key
        and row.batch_no not in covered
    ]
    actual = [row for row in month if row.dumped_at and row.dumped_at[:10] == key]
    planned = {
        e["batch_no"]
        for e in (current or {}).get("events", [])
        if e["stage"] == "dump" and e["change_kind"] != "removed"
    }
    arrivals = {
        e["batch_no"]
        for e in (current or {}).get("events", [])
        if e.get("actual_missing")
    }
    details = [
        row
        for row in batches
        if row in actual
        or (planned | arrivals).intersection([row.batch_no, *row.members])
        or row.source_date == key
        or (row.inoculated_at or "")[:10] == key
        or any(a.event_date == key for a in row.anomalies)
        or any(c.event_date == key for c in row.changes)
    ]
    pending = [
        f"{c['batch_no']} {c['change_label']}待处理"
        for c in changes
        if schedule_tracking.pending_change(c)
    ]
    for batch in details:
        if (
            arrivals.intersection([batch.batch_no, *batch.members])
            and not batch.inoculated_at
        ):
            pending.append(f"{batch.batch_no} 未登记进罐")
        issue = batch.review_reason
        if batch in actual and batch.yield_kg is None:
            issue = issue or "产量缺失"
        if (
            planned.intersection([batch.batch_no, *batch.members])
            and not batch.dumped_at
        ):
            issue = issue or "未登记放罐"
        if issue:
            pending.append(f"{batch.batch_no} {issue}")
    return DailyProduct(
        pending=pending,
        product=product,
        name=PRODUCT_NAMES[product],
        workshop=WORKSHOPS[product],
        planned=len(planned),
        actual=len({m for row in actual for m in _dr_split_batch(row.batch_no)}),
        output=_sum(actual),
        month_output=_sum(month),
        batches=details,
        changes=changes,
        anomalies=anomalies,
    )


async def _live(
    db: AsyncSession, day: date, products: list[str], today: date
) -> DailyContent:
    items = []
    for product in products:
        data = await schedule_daily_service.build_daily_summary(
            db,
            product_code=product,
            date_from=day.replace(day=1),
            date_to=day,
            today=today,
            tank_history=True,
        )
        for row in data["batches"]:
            row["changes"] = [
                c for c in row["changes"] if c["event_date"] == day.isoformat()
            ]
            row["anomalies"] = [
                a for a in row["anomalies"] if a["event_date"] == day.isoformat()
            ]
        items.append(summarize(product, day, data))
    return DailyContent(day=day, items=items)


async def read_report(
    db: AsyncSession,
    day: date,
    products: list[str],
    today: date,
    version: int | None = None,
) -> DailyReport:
    model = DailyReportVersion
    scope = (
        model.report_date == day,
        model.products == ",".join(products),
        model.is_deleted.is_(False),
    )
    rows = (
        await db.execute(
            select(
                model.version,
                model.author,
                model.created_at,
                model.reason,
                model.digest,
            )
            .where(*scope)
            .order_by(model.version.desc())
        )
    ).mappings()
    versions = [ReportRevision.model_validate(row) for row in rows]
    if version is not None:
        stored = await db.scalar(select(model).where(*scope, model.version == version))
        if stored is None:
            raise HTTPException(404, "未找到该日期和产品范围的归档版本")
        return DailyReport(
            content=DailyContent.model_validate(stored.content),
            digest=stored.digest,
            versions=versions,
            version=version,
        )
    content = await _live(db, day, products, today)
    encoded = json.dumps(
        content.model_dump(mode="json"), sort_keys=True, ensure_ascii=False
    )
    return DailyReport(
        content=content,
        digest=hashlib.sha256(encoded.encode()).hexdigest(),
        versions=versions,
    )


async def archive_report(
    db: AsyncSession,
    day: date,
    products: list[str],
    today: date,
    digest: str,
    expected_version: int,
    reason: str,
    user: User,
) -> DailyReport:
    if day > today:
        raise HTTPException(422, "未来日期不可归档")
    scope = ",".join(products)
    await db.execute(
        select(
            func.pg_advisory_xact_lock(
                func.hashtext(f"production.report:{day}:{scope}")
            )
        )
    )
    report = await read_report(db, day, products, today)
    latest = report.versions[0] if report.versions else None
    if latest and latest.digest == digest == report.digest:
        return await read_report(db, day, products, today, latest.version)
    if report.digest != digest or (latest.version if latest else 0) != expected_version:
        raise HTTPException(409, "内容或归档版本已变更，请刷新后核对")
    if latest and not reason.strip():
        raise HTTPException(422, "请填写修订原因")
    revision = DailyReportVersion(
        report_date=day,
        products=scope,
        version=expected_version + 1,
        author=user.name or user.username,
        created_by=user.id,
        updated_by=user.id,
        reason=reason.strip() or "首次归档",
        digest=digest,
        content=report.content.model_dump(mode="json"),
    )
    db.add(revision)
    await db.flush()
    result = await read_report(db, day, products, today, revision.version)
    await db.commit()
    return result
