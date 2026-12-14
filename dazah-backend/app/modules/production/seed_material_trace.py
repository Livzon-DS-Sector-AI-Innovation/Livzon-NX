"""Raw material trace for the confirmed doramectin batch numbering rule."""

import re
from collections import defaultdict
from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production.dr_models import DrFermentationBatch
from app.modules.production.seed_culture_models import SeedCulture
from app.shared.schemas import ApiResponse

DORAMECTIN = "多拉菌素"
DR_WORKSHOP_PAGE = "production:batches:workshop-201-3"

# Slashes and hyphens may be part of a lot number.
_LOT_SEPARATOR = r"[[:space:]]*[,，、;；\r\n]+[[:space:]]*"
_PYTHON_LOT_SEPARATOR = re.compile(r"[,，、;；\r\n]+")
_MATERIAL_FIELDS = (
    ("glucose_batch", "葡萄糖"),
    ("maltodextrin_batch", "麦芽糊精"),
    ("cottonseed_meal_batch", "棉籽饼粉"),
    ("yeast_extract_batch", "酵母浸粉"),
    ("calcium_carbonate_batch", "碳酸钙"),
    ("dimethylbutyric_acid_batch", "二甲基丁酸"),
    ("antifoam_batch", "消泡剂"),
)


class SeedMaterialTraceItem(BaseModel):
    seed_record_id: UUID
    seed_batch_no: str
    prepare_date: date | None
    materials: list[str]
    status: Literal[
        "linked", "date_conflict", "date_unknown", "unlinked", "ambiguous", "restricted"
    ]
    fermentation_batch_no: str | None = None
    received_date: date | None = None


class SeedMaterialTraceResponse(ApiResponse):
    data: list[SeedMaterialTraceItem]


def _received_date(raw_date: str | None) -> date | None:
    if not raw_date:
        return None
    match = re.fullmatch(r"(\d{4})[-./](\d{1,2})[-./](\d{1,2})", raw_date.strip())
    if match is None:
        return None
    try:
        year, month, day = map(int, match.groups())
        return date(year, month, day)
    except ValueError:
        return None


def _trace_item(
    seed: SeedCulture,
    lot_no: str,
    fermentation: list[DrFermentationBatch],
    can_read_downstream: bool,
) -> SeedMaterialTraceItem:
    materials = [
        name
        for field, name in _MATERIAL_FIELDS
        if any(
            part.strip().upper() == lot_no
            for part in _PYTHON_LOT_SEPARATOR.split(getattr(seed, field) or "")
        )
    ]
    item = SeedMaterialTraceItem(
        seed_record_id=seed.id,
        seed_batch_no=seed.batch_no,
        prepare_date=seed.prepare_date,
        materials=materials,
        status="unlinked" if can_read_downstream else "restricted",
    )
    if len(fermentation) > 1:
        item.status = "ambiguous"
    elif len(fermentation) == 1:
        match = fermentation[0]
        item.fermentation_batch_no = match.batch_no
        item.received_date = _received_date(match.tank_date)
        if item.received_date is None or item.prepare_date is None:
            item.status = "date_unknown"
        elif item.received_date < item.prepare_date:
            item.status = "date_conflict"
        else:
            item.status = "linked"
    return item


async def search_seed_material_trace(
    session: AsyncSession,
    *,
    lot_no: str,
    page: int,
    page_size: int,
    can_read_downstream: bool,
) -> tuple[list[SeedMaterialTraceItem], int]:
    """Find source flask records and their unique same-number fermentation records."""
    lot_no = lot_no.strip().upper()
    conditions = [
        func.array_position(
            func.regexp_split_to_array(
                func.upper(func.btrim(getattr(SeedCulture, field), " \t\r\n")),
                _LOT_SEPARATOR,
            ),
            lot_no,
        ).is_not(None)
        for field, _ in _MATERIAL_FIELDS
    ]
    query = select(SeedCulture).where(
        SeedCulture.is_deleted.is_(False),
        SeedCulture.product_name == DORAMECTIN,
        or_(*conditions),
    )
    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    seeds = (
        await session.scalars(
            query.order_by(SeedCulture.prepare_date.desc().nullslast(), SeedCulture.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    by_batch: dict[str, list[DrFermentationBatch]] = defaultdict(list)
    if can_read_downstream and seeds:
        fermentation = await session.scalars(
            select(DrFermentationBatch).where(
                DrFermentationBatch.is_deleted.is_(False),
                DrFermentationBatch.workshop == "201-3",
                func.upper(func.btrim(DrFermentationBatch.batch_no)).in_(
                    {seed.batch_no.strip().upper() for seed in seeds}
                ),
            )
        )
        for batch in fermentation:
            by_batch[batch.batch_no.strip().upper()].append(batch)
    return [
        _trace_item(
            seed,
            lot_no,
            by_batch.get(seed.batch_no.strip().upper(), []),
            can_read_downstream,
        )
        for seed in seeds
    ], total or 0
