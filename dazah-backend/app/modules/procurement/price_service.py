"""Material price queries and detail aggregation.

历史层（ERP 导入表）与实时层（仓储五金入库飞书镜像）是两套口径：ERP 收发存
单价为不含税价，对外展示和补价统一按 13% 增值税折算为含税价；实时入库台账
单价按台账原值展示。金额和数量只按历史层统计，实时层只补充"最近一次入库价"
与独立的明细列表，两者不相加。关键词搜索同时覆盖历史层与台账：台账里还没
有历史价的物料直接返回入库价。
"""

from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal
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

# ERP 收发存历史单价为不含税价，展示与补价口径统一加 13% 增值税
HISTORY_VAT_MULTIPLIER = Decimal("1.13")
_PRICE_SCALE = Decimal("0.0001")
_AMOUNT_SCALE = Decimal("0.01")

# 用户习惯用全角标点输入物料名（如"机封，109-18"），历史表存半角
_FULL_WIDTH_PUNCT = str.maketrans(
    {
        "，": ",",
        "（": "(",
        "）": ")",
        "：": ":",
        "；": ";",
        "？": "?",
        "！": "!",
    }
)


def with_history_vat(
    value: Decimal | None, *, scale: Decimal = _PRICE_SCALE
) -> Decimal | None:
    """历史层不含税单价折算为含税价（四舍五入到展示精度）；空值保持为空。"""
    if value is None:
        return None
    return (value * HISTORY_VAT_MULTIPLIER).quantize(scale, rounding=ROUND_HALF_UP)


def normalize_price_keyword(keyword: str | None) -> str | None:
    """全角标点归一化为半角后再检索，空白关键词返回 None。"""
    if keyword is None:
        return None
    normalized = keyword.translate(_FULL_WIDTH_PUNCT).strip()
    return normalized or None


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


def _apply_history_vat(summaries: list[MaterialPriceSummary]) -> None:
    """历史层聚合单价统一折算为含税口径。"""
    for summary in summaries:
        summary.min_price = with_history_vat(summary.min_price)
        summary.max_price = with_history_vat(summary.max_price)
        summary.avg_price = with_history_vat(summary.avg_price)


def _attach_live(
    summary: MaterialPriceSummary,
    latest: dict[str, dict[str, LivePriceRecord]],
    counts: dict[tuple[str, str], int],
) -> None:
    key = (summary.material_code, summary.unit)
    summary.live_batch_count = counts.get(key, 0)
    live = latest.get(summary.material_code, {}).get(summary.unit)
    if live is not None:
        summary.live_latest_price = live.unit_price
        summary.live_latest_date = live.data_date


def _live_keyword_matches(keyword: str, record: LivePriceRecord) -> bool:
    folded = keyword.casefold()
    name = record.material_name.translate(_FULL_WIDTH_PUNCT).casefold()
    return folded in record.material_code.casefold() or folded in name


def _live_only_summary(
    record: LivePriceRecord, batch_count: int
) -> MaterialPriceSummary:
    """台账里还没有历史价的物料：只有入库价，历史统计列留空（前端显示"-"）。"""
    record_date = record.data_date
    return MaterialPriceSummary(
        material_code=record.material_code,
        material_name=record.material_name,
        unit=record.unit,
        batch_count=0,
        supplier_count=0,
        latest_year=record_date.year if record_date else 0,
        min_price=None,
        max_price=None,
        avg_price=None,
        has_suspicious=False,
        live_batch_count=batch_count,
        live_latest_price=record.unit_price,
        live_latest_date=record_date,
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
    keyword = normalize_price_keyword(keyword)
    has_history_filter = bool(
        source_type or cost_category or sub_inventory or data_year is not None
    )
    if not (keyword or has_history_filter):
        return [], 0

    repository = MaterialPriceRepository(db)
    if keyword and not has_history_filter:
        # 纯关键词搜索：历史层命中 ∪ 五金入库台账命中，台账里还没有
        # 历史价的物料（如新采购件）也能直接搜出入库价
        return await _search_keyword_with_live(
            db,
            repository,
            keyword=keyword,
            page=page,
            page_size=page_size,
        )

    rows, total = await repository.search(
        keyword=keyword,
        source_type=source_type,
        cost_category=cost_category,
        sub_inventory=sub_inventory,
        data_year=data_year,
        page=page,
        page_size=page_size,
    )
    summaries = [MaterialPriceSummary.model_validate(row) for row in rows]
    _apply_history_vat(summaries)
    if summaries:
        codes = {summary.material_code for summary in summaries}
        live_records = await list_live_prices(db, material_codes=codes)
        latest, counts = latest_live_prices_by_unit(live_records)
        for summary in summaries:
            _attach_live(summary, latest, counts)
    return summaries, total


async def _search_keyword_with_live(
    db: AsyncSession,
    repository: MaterialPriceRepository,
    *,
    keyword: str,
    page: int,
    page_size: int,
) -> tuple[list[MaterialPriceSummary], int]:
    # 历史层聚合键是（物料编码, 计价单位），合并与分页都按该组合键进行
    matched_pairs = set(await repository.search_matched_pairs(keyword=keyword))
    # 台账侧行级收窄依赖镜像原文，全半角标点对不上时会在 SQL 层漏行，
    # 因此全量读取后在内存按编号/名称复核
    live_hits = [
        record
        for record in await list_live_prices(db)
        if _live_keyword_matches(keyword, record)
    ]
    latest_all, _counts_all = latest_live_prices_by_unit(live_hits)
    live_pairs = {
        (code, unit)
        for code, units in latest_all.items()
        for unit in units
    }
    all_pairs = sorted(matched_pairs | live_pairs)
    total = len(all_pairs)
    start = (page - 1) * page_size
    page_pairs = set(all_pairs[start : start + page_size])
    if not page_pairs:
        return [], total

    page_codes = {code for code, _unit in page_pairs}
    rows, _ = await repository.search(keyword=keyword, material_codes=page_codes)
    summaries_by_pair: dict[tuple[str, str], MaterialPriceSummary] = {}
    for row in rows:
        summary = MaterialPriceSummary.model_validate(row)
        _apply_history_vat([summary])
        summaries_by_pair[(summary.material_code, summary.unit)] = summary
    latest, counts = latest_live_prices_by_unit(
        await list_live_prices(db, material_codes=page_codes)
    )
    for summary in summaries_by_pair.values():
        _attach_live(summary, latest, counts)
    for pair in sorted(page_pairs - matched_pairs):
        code, unit = pair
        record = latest.get(code, {}).get(unit)
        if record is not None:
            summaries_by_pair[pair] = _live_only_summary(
                record, counts.get(pair, 0)
            )
    summaries = [
        summaries_by_pair[pair]
        for pair in sorted(page_pairs)
        if pair in summaries_by_pair
    ]
    return summaries, total


def _year_summary(
    data_year: int, unit: str, records: list[MaterialPriceRecord]
) -> MaterialPriceYear:
    prices = [record.unit_price for record in records] if unit else []
    return MaterialPriceYear(
        data_year=data_year,
        unit=unit,
        batch_count=len(records),
        min_price=with_history_vat(min(prices, default=None)),
        max_price=with_history_vat(max(prices, default=None)),
        avg_price=with_history_vat(
            sum(prices, Decimal("0")) / len(prices) if prices else None,
            scale=_PRICE_SCALE,
        ),
        quantity=sum(record.quantity for record in records) if unit else None,
    )


def _history_batch(batch: MaterialPriceBatch) -> MaterialPriceBatch:
    """历史批次单价与金额折算为含税口径；实时批次不经此处理。"""
    batch.unit_price = with_history_vat(batch.unit_price) or batch.unit_price
    batch.amount = with_history_vat(batch.amount, scale=_AMOUNT_SCALE) or batch.amount
    return batch


async def get_material_price_detail(
    db: AsyncSession,
    material_code: str,
) -> MaterialPriceDetail:
    records = await MaterialPriceRepository(db).list_records(material_code)
    live_records = await list_live_prices(db, material_codes={material_code})
    if not records and not live_records:
        raise ValueError("物料价格记录不存在")
    if not records:
        # 只在五金入库台账有记录的物料：没有历史年度汇总与历史批次
        latest = live_records[0]
        return MaterialPriceDetail(
            material_code=material_code,
            material_name=latest.material_name,
            unit=latest.unit,
            live_batches=[_live_to_batch(record) for record in live_records],
        )

    first = records[0]
    grouped: dict[tuple[int, str], list[MaterialPriceRecord]] = defaultdict(list)
    for record in records:
        grouped[record.data_year, record.unit.strip(" ")].append(record)
    units = sorted({unit for _, unit in grouped if unit})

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
        batches=[
            _history_batch(MaterialPriceBatch.model_validate(record))
            for record in records
        ],
        live_batches=[_live_to_batch(record) for record in live_records],
    )
