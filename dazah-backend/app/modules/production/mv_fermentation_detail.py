"""Statin batch details from production schedules and actual records."""

from collections import defaultdict
from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production import fermentation_board_service as board
from app.modules.production.fermentation_batch_actual_models import (
    FermentationBatchActual,
)
from app.modules.production.schedule_excel_models import ScheduleExcelArchive

StatinProduct = Literal["LV", "MV"]


class MvFermentationActual(BaseModel):
    inoculated_at: datetime | None
    dumped_at: datetime | None
    dump_date: date | None
    yield_kg: float | None
    remark: str | None


class StatinPlanAllocation(BaseModel):
    batch_no: str
    fermenter: str | None
    planned_inoculation_date: date | None
    planned_transfer_date: date | None
    transfer_tank: str | None
    planned_discharge_date: date | None
    discharge_tank: str | None


class StatinPlanVersion(StatinPlanAllocation):
    archive_id: UUID
    archive_name: str
    archived_at: datetime


class MvFermentationMember(StatinPlanAllocation):
    actual: MvFermentationActual | None


class MvFermentationBatch(BaseModel):
    batch_no: str
    members: list[MvFermentationMember]
    actual: MvFermentationActual | None
    plan_history: list[StatinPlanVersion] | None = None


class MvFermentationDetails(BaseModel):
    archive_name: str | None
    batches: list[MvFermentationBatch]


def _actual(item: FermentationBatchActual) -> MvFermentationActual:
    return MvFermentationActual(
        inoculated_at=item.inoculated_at,
        dumped_at=item.dumped_at,
        dump_date=item.dump_date,
        yield_kg=item.yield_kg,
        remark=item.remark,
    )


def _plan_date(value: datetime | None) -> date | None:
    # The existing board parser supplies default times for undated time cells.
    # A date from the archive is usable without presenting those defaults.
    return value.date() if value else None


def _group_plan(
    timeline: dict[str, dict[str, Any]],
) -> dict[str, list[str]]:
    scheduled = [item for item in timeline.values() if item.get("dump")]
    groups = {
        board._compact_statin_batch_nos([item["batch_no"] for item in members]): [
            item["batch_no"] for item in members
        ]
        for members in board._statin_recent_groups(scheduled)
    }
    for batch_no, item in timeline.items():
        if item.get("inoculate") and not item.get("dump"):
            groups[batch_no] = [batch_no]
    return groups


def _product_timeline(
    rows: list[list[Any]], product: StatinProduct
) -> dict[str, dict[str, Any]]:
    return {
        batch: entry
        for batch, entry in board._statin_batch_timeline(rows).items()
        if batch.startswith(f"{product}-")
    }


def _allocation(batch_no: str, entry: dict[str, Any]) -> StatinPlanAllocation:
    return StatinPlanAllocation(
        batch_no=batch_no,
        fermenter=entry.get("ferm_tank"),
        planned_inoculation_date=_plan_date(entry.get("inoculate")),
        planned_transfer_date=_plan_date(entry.get("turn_at")),
        transfer_tank=entry.get("turn_to"),
        planned_discharge_date=_plan_date(entry.get("dump")),
        discharge_tank=entry.get("dump_tank"),
    )


async def _read_plan_history(
    db: AsyncSession,
    product: StatinProduct,
    timeline: dict[str, dict[str, Any]],
    group_members: dict[str, list[str]],
) -> dict[str, list[StatinPlanVersion]]:
    # Read the parsed contents only and stream archives, which have no date index
    # on the dates inside each sheet. LV may also appear in the shared MV archive.
    archive = ScheduleExcelArchive
    products = ("LV", "MV") if product == "LV" else ("MV",)
    stream = await db.stream(
        select(archive.id, archive.file_name, archive.created_at, archive.rows)
        .where(archive.is_deleted.is_(False), archive.product_code.in_(products))
        .order_by(archive.created_at.desc(), archive.id.desc())
        .execution_options(yield_per=8)
    )
    known_members = {member for group in group_members.values() for member in group}
    versions: dict[str, list[StatinPlanVersion]] = defaultdict(list)
    previous: dict[str, StatinPlanAllocation] = {}
    try:
        async for archive_id, name, saved_at, rows in stream:
            entries = _product_timeline(rows, product)
            for member_ids in _group_plan(entries).values():
                unseen = [
                    member for member in member_ids if member not in known_members
                ]
                if unseen:
                    group_members[board._compact_statin_batch_nos(unseen)] = unseen
                    known_members.update(unseen)
                for member in member_ids:
                    entry = entries[member]
                    timeline.setdefault(member, entry)
                    allocation = _allocation(member, entry)
                    # Identical consecutive uploads contribute just one version.
                    if allocation != previous.get(member):
                        previous[member] = allocation
                        versions[member].append(
                            StatinPlanVersion(
                                **allocation.model_dump(),
                                archive_id=archive_id,
                                archive_name=name,
                                archived_at=saved_at,
                            )
                        )
    finally:
        await stream.close()
    return versions


async def read_statin_fermentation_details(
    db: AsyncSession,
    product: StatinProduct,
    *,
    include_history: bool = False,
    batch_no: str | None = None,
) -> MvFermentationDetails:
    archive = await board.load_latest_archive(db, product)
    if archive is None and product == "LV":
        archive = await board.load_latest_archive(db, "MV")
    timeline = _product_timeline(archive.rows, product) if archive else {}
    items = await board.list_batch_actuals(db, product_code=product)
    actuals = {
        item.batch_no: _actual(item)
        for item in items
        if item.inoculated_at
        or item.dumped_at
        or item.dump_date
        or item.yield_kg is not None
    }
    group_members = _group_plan(timeline)

    # Recorded compound IDs retain their original member relation even when
    # the latest plan has been changed. A compound actual stays on its own row.
    planned_members = {member for ids in group_members.values() for member in ids}
    for actual_no in actuals:
        if actual_no in group_members or actual_no in planned_members:
            continue
        group_members[actual_no] = board._statin_split_batch(actual_no) or [actual_no]

    versions = (
        await _read_plan_history(db, product, timeline, group_members)
        if include_history
        else None
    )
    selected = group_members.items()
    if batch_no is not None:
        number = batch_no.strip().upper()
        exact = group_members.get(number)
        selected = (
            {number: exact}.items()
            if exact
            else {
                key: members for key, members in selected if number in members
            }.items()
        )

    batches = []
    for number, member_ids in selected:
        members = [
            MvFermentationMember(
                **_allocation(no, timeline.get(no, {})).model_dump(),
                actual=actuals.get(no) if no != number else None,
            )
            for no in member_ids
        ]
        history = (
            sorted(
                (version for no in member_ids for version in versions.get(no, [])),
                key=lambda version: (
                    version.archived_at,
                    version.archive_id,
                    version.batch_no,
                ),
                reverse=True,
            )
            if versions is not None
            else None
        )
        batches.append(
            MvFermentationBatch(
                batch_no=number,
                members=members,
                actual=actuals.get(number),
                plan_history=history,
            )
        )
    return MvFermentationDetails(
        archive_name=archive.file_name if archive else None, batches=batches
    )


async def read_mv_fermentation_details(db: AsyncSession) -> MvFermentationDetails:
    return await read_statin_fermentation_details(db, "MV")
