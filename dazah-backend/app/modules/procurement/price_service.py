"""Material price queries and detail aggregation.

历史层（ERP 导入表）与实时层（仓储五金入库飞书镜像）是两套口径：ERP 收发存
单价为不含税价，对外展示和补价统一按 13% 增值税折算为含税价；实时入库台账
单价按台账原值展示。金额和数量只按历史层统计，实时层只补充"最近一次入库价"
与独立的明细列表，两者不相加。
"""

from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.procurement.models import MaterialPriceRecord
from app.modules.procurement.price_live_source import (
    LivePriceRecord,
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


def with_history_vat(value: Decimal, *, scale: Decimal = _PRICE_SCALE) -> Decimal:
    """历史层不含税单价折算为含税价（四舍五入到展示精度）。"""
    return (value * HISTORY_VAT_MULTIPLIER).quantize(scale, rounding=ROUND_HALF_UP)


def normalize_price_keyword(keyword: str | None) -> str | None:
    """全角标点归一化为半角后再检索，空白关键词返回 None。"""
    if keyword is None:
        return None
    normalized = keyword.translate(_FULL_WIDTH_PUNCT).strip()
    return normalized or None


def _latest_by_material(
    records: list[LivePriceRecord],
) -> tuple[dict[str, LivePriceRecord], dict[str, int]]:
    latest: dict[str, LivePriceRecord] = {}
    counts: dict[str, int] = defaultdict(int)
    for record in records:
        counts[record.material_code] += 1
        current = latest.get(record.material_code)
        if current is None or (record.data_date or date.min) > (
            current.data_date or date.min
        ):
            latest[record.material_code] = record
    return latest, dict(counts)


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
    await _enrich_live(db, summaries)
    return summaries, total


def _apply_history_vat(summaries: list[MaterialPriceSummary]) -> None:
    """历史层聚合单价统一折算为含税口径。"""
    for summary in summaries:
        summary.min_price = with_history_vat(summary.min_price)
        summary.max_price = with_history_vat(summary.max_price)
        summary.avg_price = with_history_vat(summary.avg_price)


def _attach_live(
    summary: MaterialPriceSummary,
    latest: dict[str, LivePriceRecord],
    counts: dict[str, int],
) -> None:
    summary.live_batch_count = counts.get(summary.material_code, 0)
    live = latest.get(summary.material_code)
    if live is not None:
        summary.live_latest_price = live.unit_price
        summary.live_latest_date = live.data_date


async def _enrich_live(db: AsyncSession, summaries: list[MaterialPriceSummary]) -> None:
    if not summaries:
        return
    codes = {summary.material_code for summary in summaries}
    latest, counts = _latest_by_material(
        await list_live_prices(db, material_codes=codes)
    )
    for summary in summaries:
        _attach_live(summary, latest, counts)


def _live_keyword_matches(keyword: str, record: LivePriceRecord) -> bool:
    folded = keyword.casefold()
    name = record.material_name.translate(_FULL_WIDTH_PUNCT).casefold()
    return folded in record.material_code.casefold() or folded in name


def _live_only_summary(
    record: LivePriceRecord, batch_count: int
) -> MaterialPriceSummary:
    """台账里还没有历史价的物料：只有入库价，历史统计列留零（前端显示"-"）。"""
    record_date = record.data_date
    return MaterialPriceSummary(
        material_code=record.material_code,
        material_name=record.material_name,
        unit=record.unit,
        batch_count=0,
        supplier_count=0,
        latest_year=record_date.year if record_date else 0,
        min_price=Decimal("0"),
        max_price=Decimal("0"),
        avg_price=Decimal("0"),
        has_suspicious=False,
        live_batch_count=batch_count,
        live_latest_price=record.unit_price,
        live_latest_date=record_date,
    )


async def _search_keyword_with_live(
    db: AsyncSession,
    repository: MaterialPriceRepository,
    *,
    keyword: str,
    page: int,
    page_size: int,
) -> tuple[list[MaterialPriceSummary], int]:
    matched_codes = set(await repository.search_matched_codes(keyword=keyword))
    # 台账侧行级收窄依赖镜像原文，全半角标点对不上时会在 SQL 层漏行，
    # 因此全量读取后在内存按编号/名称复核
    live_hits = [
        record
        for record in await list_live_prices(db)
        if _live_keyword_matches(keyword, record)
    ]
    live_hit_codes = {record.material_code for record in live_hits}
    all_codes = sorted(matched_codes | live_hit_codes)
    total = len(all_codes)
    start = (page - 1) * page_size
    page_codes = set(all_codes[start : start + page_size])
    if not page_codes:
        return [], total

    rows, _ = await repository.search(keyword=keyword, material_codes=page_codes)
    summaries = [MaterialPriceSummary.model_validate(row) for row in rows]
    _apply_history_vat(summaries)
    latest, counts = _latest_by_material(
        await list_live_prices(db, material_codes=page_codes)
    )
    for summary in summaries:
        _attach_live(summary, latest, counts)
    for code in sorted(page_codes - matched_codes):
        record = latest.get(code)
        if record is not None:
            summaries.append(_live_only_summary(record, counts.get(code, 0)))
    summaries.sort(key=lambda summary: summary.material_code)
    return summaries, total


def _year_summary(
    data_year: int, records: list[MaterialPriceRecord]
) -> MaterialPriceYear:
    prices = [record.unit_price for record in records]
    return MaterialPriceYear(
        data_year=data_year,
        batch_count=len(records),
        min_price=with_history_vat(min(prices)),
        max_price=with_history_vat(max(prices)),
        avg_price=with_history_vat(sum(prices, Decimal("0")) / len(prices)),
        quantity=sum(record.quantity for record in records),
    )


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
    grouped: dict[int, list[MaterialPriceRecord]] = defaultdict(list)
    for record in records:
        grouped[record.data_year].append(record)

    sub_inventory = "、".join(
        dict.fromkeys(
            record.sub_inventory for record in records if record.sub_inventory
        )
    )
    return MaterialPriceDetail(
        material_code=first.material_code,
        material_name=first.material_name,
        material_alias=first.material_alias,
        unit=first.unit,
        material_category=first.material_category,
        cost_category=first.cost_category,
        sub_inventory=sub_inventory,
        years=[_year_summary(year, rows) for year, rows in sorted(grouped.items())],
        batches=[
            _history_batch(MaterialPriceBatch.model_validate(record))
            for record in records
        ],
        live_batches=[_live_to_batch(record) for record in live_records],
    )


def _history_batch(batch: MaterialPriceBatch) -> MaterialPriceBatch:
    """历史批次单价与金额折算为含税口径；实时批次不经此处理。"""
    batch.unit_price = with_history_vat(batch.unit_price)
    batch.amount = with_history_vat(batch.amount, scale=_AMOUNT_SCALE)
    return batch
