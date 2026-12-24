"""Scope-specific, read-only ledger projections. No raw rows in model input."""

import re
from collections import defaultdict
from datetime import date, timedelta

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production.broth_receive_models import BrothReceive
from app.modules.production.dr_models import DrFermentationBatch as DrBatch
from app.modules.production.fa450_feishu import normalize_batch, read_snapshot
from app.modules.production.fermentation_batch_actual_models import (
    FermentationBatchActual as Actual,
)
from app.modules.production.fl_models import FlBatch
from app.modules.production.inquiry_schemas import Dataset
from app.modules.production.inquiry_schemas import InquiryRow as Row
from app.modules.production.insight_schemas import Signal
from app.modules.production.insight_scope import Scope
from app.modules.production.lv_reporting import _date, reconcile_lv
from app.modules.production.lv_workbook import LV_WORKBOOK
from app.modules.production.mc_crude_extract_models import FermentationLiquid as Liquid
from app.modules.production.mv_workbook import MV_WORKBOOK
from app.modules.production.schedule_planned_events import PlannedEvent


async def statin_rows(
    db: AsyncSession,
    scope: Scope,
    actuals: dict[str, Actual],
    events: list[PlannedEvent],
) -> list[Row]:
    from app.modules.production.inquiry_data import tank

    if scope.product == "LV":
        snapshot = await read_snapshot(db, layout=LV_WORKBOOK)
        _, info = reconcile_lv(actuals, events, snapshot.rows)
        return [
            Row(
                batch=batch,
                day=item["source_date"],
                tank=tank(item["actual_tanks"][0])
                if len(item["actual_tanks"]) == 1
                else "",
                kg=item["source_kg"],
                kind=item["review_reason"] or "飞书实绩",
            )
            for batch, item in info.items()
            if scope.batch.fullmatch(batch)
        ]
    snapshot = await read_snapshot(db, layout=MV_WORKBOOK)
    groups: dict[str, list[dict[str, str]]] = defaultdict(list)
    for entry in snapshot.rows:
        key = normalize_batch(entry.batch)
        if entry.section == "summary" and scope.batch.fullmatch(key):
            groups[key].append(entry.values)
    result = []
    for batch, lines in groups.items():
        values = lines[0] if len(lines) == 1 else {}
        unit = tank(normalize_batch(values.get("U", "")))
        result.append(
            Row(
                day=_date(values.get("AQ", "")),
                batch=batch,
                tank=unit,
                kind="飞书实绩" if unit else "罐号待核对",
                detail="仅核对罐号及放罐日期，产量请查平台登记",
            )
        )
    return result


async def _receipts(db: AsyncSession, scope: Scope) -> list[Row]:
    from app.modules.production.inquiry_data import tank

    if scope.product == "MC":
        lots = await db.execute(
            select(Liquid.batch_no, Liquid.create_date, Liquid.product_qty).where(
                Liquid.is_deleted.is_(False)
            )
        )
        return [
            Row(batch=number, day=day, kind="发酵液接收", kg=amount)
            for number, day, amount in lots
            if scope.batch.fullmatch(number)
        ]
    if scope.product == "DR":
        entries = await db.execute(
            select(DrBatch.batch_no, DrBatch.tank_date).where(
                DrBatch.is_deleted.is_(False), DrBatch.workshop == scope.workshop
            )
        )
        records = []
        for key, stamp in entries:
            number = re.sub(r"\s+中试$", "", key.strip())
            if scope.batch.fullmatch(number):
                records.append(
                    Row(
                        batch=number,
                        day=_date(stamp or ""),
                        kind="接收批次" if number == key.strip() else "中试接收批次",
                    )
                )
        return records
    received = await db.execute(
        select(
            BrothReceive.received_batch,
            BrothReceive.receive_time,
            BrothReceive.fermenter_no,
        ).where(
            BrothReceive.is_deleted.is_(False), BrothReceive.workshop == scope.workshop
        )
    )
    return [
        Row(
            batch=number,
            day=stamp.date() if stamp else None,
            tank=tank(unit),
            kind="接收记录",
        )
        for number, stamp, unit in received
        if scope.batch.fullmatch(number)
    ]


async def other_rows(
    db: AsyncSession, scope: Scope, sources: list[Dataset]
) -> dict[Dataset, list[Row]]:
    if scope.stage == "extraction":
        return {"receipts": await _receipts(db, scope)}
    if scope.stage != "premix":
        raise HTTPException(403, "无权查询该工段")
    from app.modules.production.fl_board_api import (
        _STAGE_FIELDS,
        _build_batch_index,
        _warehouse_rows,
    )

    result: dict[Dataset, list[Row]] = {}
    if "flow" in sources:
        batches = await db.scalars(select(FlBatch).where(FlBatch.is_deleted.is_(False)))
        result["flow"] = [
            Row(
                batch=b.batch_no,
                day=b.order_date,
                kind="预混剂计划",
                detail="、".join(
                    f"{label} {value}"
                    for _, field, label in _STAGE_FIELDS
                    if (value := getattr(b, field))
                ),
            )
            for b in batches
            if scope.batch.fullmatch(b.batch_no)
        ]
    if "inbound" in sources:
        warehouse = await _warehouse_rows(db)
        if warehouse is None:
            raise HTTPException(424, "仓储入库快照暂不可用，无法核对实际入库")
        result["inbound"] = [
            Row(
                batch=number, day=item["inbound_date"], kind="已确认入库", kg=item["kg"]
            )
            for number, item in _build_batch_index(warehouse).items()
            if item["confirmed"]
            and item["inbound_date"]
            and scope.batch.fullmatch(number)
        ]
    return result


async def other_signals(
    db: AsyncSession, scope: Scope, today: date
) -> tuple[list[Signal], bool, int]:
    start = today - timedelta(days=89)
    if scope.stage == "extraction":
        receipts = await _receipts(db, scope)
        signals = [
            Signal(
                kind="数据核对",
                day=r.day or today,
                target=r.batch,
                title="核对接收日期或数量",
                evidence=[
                    f"{r.batch} 接收日期 {r.day or '缺失'}，台账产品量 "
                    f"{str(r.kg) + ' kg' if r.kg is not None else '未记录'}。"
                ],
            )
            for r in receipts
            if r.day is None
            or (start <= r.day <= today and r.kg is not None and r.kg <= 0)
        ]
        return (
            signals,
            bool(receipts),
            sum(1 for r in receipts if r.day and start <= r.day <= today),
        )
    planned = await db.execute(
        select(FlBatch.batch_no, FlBatch.inbound_date).where(
            FlBatch.is_deleted.is_(False)
        )
    )
    dates = {number: day for number, day in planned if scope.batch.fullmatch(number)}
    try:
        confirmed = (await other_rows(db, scope, ["inbound"]))["inbound"]
    except HTTPException as exc:
        if exc.status_code != 424:
            raise
        return [], False, 0
    done = {r.batch for r in confirmed}
    signals = [
        Signal(
            kind="数据核对",
            day=day,
            target=number,
            title="核对仓储入库记录",
            evidence=[f"{number} 计划入库日 {day}，未匹配到已确认入库记录。"],
        )
        for number, day in dates.items()
        if day and start <= day < today and number not in done
    ]
    return (
        signals,
        True,
        sum(1 for r in confirmed if r.day and start <= r.day <= today),
    )
