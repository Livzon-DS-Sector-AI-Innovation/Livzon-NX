"""Material price queries and detail aggregation.

历史层（ERP 导入表）与实时层（仓储五金入库飞书镜像）是两套口径：金额和数量
只按历史层统计，实时层只补充"最近一次入库价"与独立的明细列表，两者不相加。
"""

from collections import defaultdict
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.procurement.models import MaterialPriceRecord
from app.modules.procurement.price_live_source import (
    LivePriceRecord,
    latest_live_prices_by_unit,
    list_live_prices,
)
from app.modules.procurement.repository import MaterialPriceRepository
from app.modules.procurement.schemas import (
    MaterialPriceBatch,
    MaterialPriceDetail,
    MaterialPriceSummary,
    MaterialPriceYear,
)


def _live_to_batch(record: LivePriceRecord) -> MaterialPriceBatch:
    record_date = record.data_date
    return MaterialPriceBatch(
        id=uuid5(
            NAMESPACE_URL,
            "warehouse_live:"
            f"{record.material_code}:{record.batch_no}:{record_date}:"
            f"{record.unit_price}:{record.quantity}",
        ),
        data_year=record_date.year if record_date else 0,
        data_date=record_date,
        doc_no="",
        department=record.department,
        sub_inventory="五金备件仓",
        batch_no=record.batch_no,
        supplier_name=record.supplier_name,
        unit=record.unit,
        unit_price=record.unit_price,
        quantity=record.quantity,
        amount=record.amount,
        price_flag="normal",
        source_type="warehouse_live",
    )


async def search_material_prices(
    db: AsyncSession,
    *,
    keyword: str | None = None,
    source_type: str | None = None,
    cost_category: str | None = None,
    sub_inventory: str | None = None,
    data_year: int | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[MaterialPriceSummary], int]:
    if not (
        (keyword and keyword.strip())
        or source_type
        or cost_category
        or sub_inventory
        or data_year is not None
    ):
        return [], 0

    rows, total = await MaterialPriceRepository(db).search(
        keyword=keyword,
        source_type=source_type,
        cost_category=cost_category,
        sub_inventory=sub_inventory,
        data_year=data_year,
        page=page,
        page_size=page_size,
    )
    summaries = [MaterialPriceSummary.model_validate(row) for row in rows]
    if summaries:
        codes = {summary.material_code for summary in summaries}
        live_records = await list_live_prices(db, material_codes=codes)
        latest, counts = latest_live_prices_by_unit(live_records)
        for summary in summaries:
            key = (summary.material_code, summary.unit)
            summary.live_batch_count = counts.get(key, 0)
            live = latest.get(summary.material_code, {}).get(summary.unit)
            if live is not None:
                summary.live_latest_price = live.unit_price
                summary.live_latest_date = live.data_date
    return summaries, total


def _year_summary(
    data_year: int, unit: str, records: list[MaterialPriceRecord]
) -> MaterialPriceYear:
    prices = [record.unit_price for record in records] if unit else []
    return MaterialPriceYear(
        data_year=data_year,
        unit=unit,
        batch_count=len(records),
        min_price=min(prices, default=None),
        max_price=max(prices, default=None),
        avg_price=sum(prices) / len(prices) if prices else None,
        quantity=sum(record.quantity for record in records) if unit else None,
    )


async def get_material_price_detail(
    db: AsyncSession,
    material_code: str,
) -> MaterialPriceDetail:
    records = await MaterialPriceRepository(db).list_records(material_code)
    if not records:
        raise ValueError("物料价格记录不存在")

    first = records[0]
    grouped: dict[tuple[int, str], list[MaterialPriceRecord]] = defaultdict(list)
    for record in records:
        grouped[record.data_year, record.unit.strip(" ")].append(record)
    units = sorted({unit for _, unit in grouped if unit})

    live_records = await list_live_prices(db, material_codes={material_code})

    sub_inventory = "、".join(
        dict.fromkeys(
            record.sub_inventory for record in records if record.sub_inventory
        )
    )
    return MaterialPriceDetail(
        material_code=first.material_code,
        material_name=first.material_name,
        material_alias=first.material_alias,
        unit="、".join(units),
        material_category=first.material_category,
        cost_category=first.cost_category,
        sub_inventory=sub_inventory,
        years=[
            _year_summary(year, unit, rows)
            for (year, unit), rows in sorted(grouped.items())
        ],
        batches=[MaterialPriceBatch.model_validate(record) for record in records],
        live_batches=[_live_to_batch(record) for record in live_records],
    )
