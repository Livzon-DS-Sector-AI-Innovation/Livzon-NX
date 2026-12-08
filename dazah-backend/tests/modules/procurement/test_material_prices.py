"""Unit and API tests for material price queries."""

from dataclasses import replace
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.procurement import api, price_service
from app.modules.procurement.models import MaterialPriceRecord
from app.modules.procurement.repository import MaterialPriceRepository
from app.modules.procurement.schemas import (
    MaterialPriceDetail,
    MaterialPriceSummary,
)


def make_record(
    *,
    code: str = "51069308",
    year: int = 2025,
    price: str = "34.12",
    quantity: str = "10",
    batch: str = "B001",
    supplier: str = "测试供应商",
    sub_inventory: str = "C03 五金备件仓",
    flag: str = "normal",
) -> SimpleNamespace:
    unit_price = Decimal(price)
    qty = Decimal(quantity)
    return SimpleNamespace(
        id=uuid4(),
        data_year=year,
        data_date=None,
        doc_no="",
        department="",
        sub_inventory=sub_inventory,
        batch_no=batch,
        material_code=code,
        material_name="隔膜垫,DN15卫生级",
        material_alias="隔膜垫",
        unit="片",
        material_category="五金机械.机械五金辅材",
        cost_category="五金备件",
        unit_price=unit_price,
        quantity=qty,
        amount=(qty * unit_price).quantize(Decimal("0.01")),
        supplier_name=supplier,
        price_flag=flag,
        source_type="erp_stock",
        source_file="cux.xls",
        source_sheet="Sheet1",
        source_row=4,
        is_deleted=False,
    )


class FakePriceRepository:
    records: list[SimpleNamespace] = []

    def __init__(self, session=None) -> None:
        self.session = session

    @classmethod
    def _matches(
        cls,
        row: SimpleNamespace,
        *,
        keyword: str | None,
        material_codes: set[str] | None,
    ) -> bool:
        if keyword and not (
            keyword in row.material_code or keyword in row.material_name
        ):
            return False
        if material_codes is not None and row.material_code not in material_codes:
            return False
        return True

    async def search(self, **kwargs):
        keyword = kwargs.get("keyword")
        material_codes = kwargs.get("material_codes")
        rows = [
            row
            for row in self.records
            if self._matches(
                row, keyword=keyword, material_codes=material_codes
            )
        ]
        if not rows:
            return [], 0
        summary = {
            "material_code": rows[0].material_code,
            "material_name": rows[0].material_name,
            "unit": rows[0].unit,
            "cost_category": rows[0].cost_category,
            "sub_inventory": "C03 五金备件仓",
            "batch_count": len(rows),
            "supplier_count": 1,
            "latest_year": max(row.data_year for row in rows),
            "min_price": min(row.unit_price for row in rows),
            "max_price": max(row.unit_price for row in rows),
            "avg_price": sum(row.unit_price for row in rows) / len(rows),
            "has_suspicious": any(row.price_flag == "suspicious" for row in rows),
        }
        return ([summary], 1) if rows else ([], 0)

    async def search_matched_pairs(self, **kwargs):
        keyword = kwargs.get("keyword")
        return sorted(
            {
                (row.material_code, row.unit)
                for row in self.records
                if self._matches(row, keyword=keyword, material_codes=None)
            }
        )

    async def list_records(self, material_code: str):
        return [row for row in self.records if row.material_code == material_code]


@pytest.fixture(autouse=True)
def fake_price_repository(monkeypatch):
    FakePriceRepository.records = [
        make_record(year=2024, price="30.00", batch="B1"),
        make_record(year=2025, price="34.12", batch="B2"),
        make_record(year=2025, price="95.00", batch="B3", flag="suspicious"),
    ]
    monkeypatch.setattr(
        price_service,
        "MaterialPriceRepository",
        FakePriceRepository,
    )

    async def fake_live_prices(
        db,
        *,
        material_codes=None,
        keyword=None,
        limit=5000,
    ):
        from datetime import date
        from decimal import Decimal

        from app.modules.procurement.price_live_source import LivePriceRecord

        records = [
            LivePriceRecord(
                material_code="51069308",
                material_name="隔膜垫,DN15卫生级",
                unit="片",
                unit_price=Decimal("36.00"),
                quantity=Decimal("5"),
                amount=Decimal("180.00"),
                supplier_name="实时供应商",
                department="101-2 车间",
                batch_no="25-101-2/12-28",
                data_date=date(2026, 10, 1),
            ),
            # 只在台账有、历史价表没有的物料
            LivePriceRecord(
                material_code="51999999",
                material_name="隔膜垫圈,不锈钢定制",
                unit="件",
                unit_price=Decimal("88.00"),
                quantity=Decimal("2"),
                amount=Decimal("176.00"),
                supplier_name="实时供应商",
                department="101-2 车间",
                batch_no="26-101-2/11-20",
                data_date=date(2026, 11, 20),
            ),
        ]
        if material_codes:
            records = [
                record
                for record in records
                if record.material_code in material_codes
            ]
        return records

    monkeypatch.setattr(price_service, "list_live_prices", fake_live_prices)
    yield


@pytest.fixture
async def price_http(db_session: AsyncSession):
    test_app = FastAPI()
    test_app.include_router(api.router, prefix="/api/v1/procurement")
    test_app.dependency_overrides[get_db] = lambda: db_session
    async with AsyncClient(
        transport=ASGITransport(app=test_app), base_url="http://test"
    ) as client:
        yield client


@pytest.mark.anyio
async def test_search_returns_aggregated_summary():
    # 关键词只命中历史层（台账-only 的 51999999 名称不含该片段）
    async with _session() as session:
        rows, total = await price_service.search_material_prices(
            session, keyword="DN15卫生级"
        )
    assert total == 1
    assert rows[0].material_code == "51069308"
    assert rows[0].batch_count == 3
    assert rows[0].has_suspicious is True
    assert isinstance(rows[0], MaterialPriceSummary)
    # 历史层单价统一加 13% 税：min 30.00 / max 95.00 / avg 53.04
    assert rows[0].min_price == Decimal("33.9000")
    assert rows[0].max_price == Decimal("107.3500")
    assert rows[0].avg_price == Decimal("59.9352")
    # 实时层只补充最近入库价，不并入历史金额统计，也不加税
    assert rows[0].live_batch_count == 1
    assert rows[0].live_latest_price == Decimal("36.00")


@pytest.mark.anyio
async def test_search_normalizes_full_width_punctuation():
    """用户用全角逗号输入（如"隔膜垫，DN15"）也要能命中半角存储的名称。"""
    async with _session() as session:
        rows, total = await price_service.search_material_prices(
            session, keyword="隔膜垫，DN15"
        )
    assert total == 1
    assert rows[0].material_code == "51069308"


def test_normalize_price_keyword_variants():
    normalize = price_service.normalize_price_keyword
    assert normalize(None) is None
    assert normalize("   ") is None
    assert normalize(" 机封，109（新）：备件 ") == "机封,109(新):备件"


@pytest.mark.anyio
async def test_search_merges_history_and_live_only_materials():
    """关键词同时命中历史价表与台账-only 物料时，结果合并并按编码排序。"""
    async with _session() as session:
        rows, total = await price_service.search_material_prices(
            session, keyword="隔膜垫"
        )
    assert total == 2
    assert [row.material_code for row in rows] == ["51069308", "51999999"]
    history = rows[0]
    assert history.batch_count == 3
    assert history.avg_price == Decimal("59.9352")
    live_only = rows[1]
    assert live_only.batch_count == 0
    assert live_only.avg_price is None
    assert live_only.live_batch_count == 1
    assert live_only.live_latest_price == Decimal("88.00")
    assert live_only.latest_year == 2026


@pytest.mark.anyio
async def test_search_without_match_returns_empty():
    async with _session() as session:
        rows, total = await price_service.search_material_prices(
            session, keyword="不存在的物料"
        )
    assert rows == []
    assert total == 0

@pytest.mark.anyio
async def test_search_without_ask_returns_empty():
    """未输入关键词且未带筛选时，不返回全量数据。"""
    async with _session() as session:
        rows, total = await price_service.search_material_prices(session)
    assert rows == []
    assert total == 0


@pytest.mark.anyio
async def test_detail_aggregates_years_and_dedupes_warehouses():
    async with _session() as session:
        detail = await price_service.get_material_price_detail(session, "51069308")
    assert isinstance(detail, MaterialPriceDetail)
    assert detail.material_code == "51069308"
    assert len(detail.batches) == 3
    assert [item.data_year for item in detail.years] == [2024, 2025]
    year_2025 = detail.years[1]
    assert year_2025.batch_count == 2
    # 历史层年度汇总同样加 13% 税：34.12 / 95.00
    assert year_2025.min_price == Decimal("38.5556")
    assert year_2025.max_price == Decimal("107.3500")
    assert detail.sub_inventory == "C03 五金备件仓"
    # 历史批次单价与金额折算含税：30.00 → 33.90，300.00 → 339.00
    assert detail.batches[0].unit_price == Decimal("33.9000")
    assert detail.batches[0].amount == Decimal("339.00")
    assert len(detail.live_batches) == 1
    assert detail.live_batches[0].source_type == "warehouse_live"
    assert detail.live_batches[0].supplier_name == "实时供应商"
    assert detail.live_batches[0].data_year == 2026
    # 实时入库批次保持台账原值，不加税
    assert detail.live_batches[0].unit_price == Decimal("36.00")


@pytest.mark.anyio
async def test_detail_for_live_only_material():
    """只在台账有的物料也能出详情：历史区块为空，入库明细为台账原值。"""
    async with _session() as session:
        detail = await price_service.get_material_price_detail(session, "51999999")
    assert detail.material_code == "51999999"
    assert detail.material_name == "隔膜垫圈,不锈钢定制"
    assert detail.years == []
    assert detail.batches == []
    assert len(detail.live_batches) == 1
    assert detail.live_batches[0].unit_price == Decimal("88.00")


@pytest.mark.anyio
async def test_detail_missing_material_raises():
    async with _session() as session:
        with pytest.raises(ValueError):
            await price_service.get_material_price_detail(session, "00000000")


@pytest.mark.anyio
async def test_material_prices_api_lists_and_returns_detail(price_http):
    response = await price_http.get(
        "/api/v1/procurement/material-prices", params={"keyword": "隔膜垫"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["meta"]["total"] == 2
    assert body["data"][0]["material_code"] == "51069308"

    detail = await price_http.get("/api/v1/procurement/material-prices/51069308")
    assert detail.status_code == 200
    payload = detail.json()["data"]
    assert payload["material_code"] == "51069308"
    assert len(payload["years"]) == 2


@pytest.mark.anyio
async def test_search_limits_price_aggregates_to_recent_three_years(
    db_session: AsyncSession,
) -> None:
    """推荐口径：列表单价统计只取近 3 年（最新年度-2 起），计数保留全历史。"""
    code = "51069399"
    for year, price in [
        (2021, "5.00"),
        (2022, "6.00"),
        (2024, "10.00"),
        (2025, "20.00"),
        (2026, "40.00"),
    ]:
        db_session.add(
            MaterialPriceRecord(
                material_code=code,
                material_name="三年窗口物料",
                unit="个",
                data_year=year,
                unit_price=Decimal(price),
                quantity=Decimal("1"),
                row_key=uuid4().hex,
            )
        )
    await db_session.flush()

    repository = MaterialPriceRepository(db_session)
    rows, total = await repository.search(keyword="三年窗口", page=1, page_size=10)
    assert total == 1
    row = rows[0]
    assert row["batch_count"] == 5
    assert int(row["latest_year"]) == 2026
    # 近 3 年 = 2024-2026：10.00 / 20.00 / 40.00
    assert Decimal(str(row["min_price"])) == Decimal("10.00")
    assert Decimal(str(row["max_price"])) == Decimal("40.00")
    assert round(Decimal(str(row["avg_price"])), 4) == Decimal("23.3333")


@pytest.mark.anyio
async def test_latest_prices_by_unit_returns_recent_three_year_max(
    db_session: AsyncSession,
) -> None:
    """补价推荐价 = 近 3 年最高价（不含税原值），旧年度不参与。"""
    code = "51069400"
    for year, price in [(2021, "100.00"), (2025, "12.00"), (2026, "18.00")]:
        db_session.add(
            MaterialPriceRecord(
                material_code=code,
                material_name="补价窗口物料",
                unit="个",
                data_year=year,
                unit_price=Decimal(price),
                quantity=Decimal("1"),
                row_key=uuid4().hex,
            )
        )
    await db_session.flush()

    repository = MaterialPriceRepository(db_session)
    prices = await repository.latest_prices_by_unit({code})
    entry = prices[code]["个"]
    assert entry.unit_price == Decimal("18.00")
    assert entry.material_name == "补价窗口物料"


@pytest.mark.anyio
async def test_material_price_apis_keep_units_separate(
    price_http: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        price_service, "MaterialPriceRepository", MaterialPriceRepository
    )
    code = "51069308"
    for unit, year, price, quantity in [
        ("片", 2024, "10", "2"),
        ("片", 2025, "20", "3"),
        (" 片 ", 2025, "30", "4"),
        ("盒", 2025, "200", "1"),
        ("", 2025, "800", "9"),
    ]:
        db_session.add(
            MaterialPriceRecord(
                material_code=code,
                material_name="单位分组回归物料",
                unit=unit,
                data_year=year,
                unit_price=Decimal(price),
                quantity=Decimal(quantity),
                row_key=uuid4().hex,
            )
        )
    await db_session.flush()

    original_live = price_service.list_live_prices

    async def mixed_live_prices(db, *, material_codes=None, keyword=None, limit=None):
        # 关键词合并搜索会先全量读取台账再按编码复核；这里只保留测试关注的编码
        (piece,) = [
            row
            for row in await original_live(db, material_codes=material_codes)
            if row.material_code == code
        ]
        return [
            replace(
                piece, unit="盒", unit_price=Decimal("210"), data_date=date(2026, 11, 1)
            ),
            piece,
            replace(
                piece, unit="", unit_price=Decimal("900"), data_date=date(2026, 12, 1)
            ),
        ]

    monkeypatch.setattr(price_service, "list_live_prices", mixed_live_prices)
    base = "/api/v1/procurement/material-prices"

    summaries = {}
    for page in range(1, 4):
        response = await price_http.get(
            base, params={"keyword": code, "page": page, "page_size": 1}
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["meta"]["total"] == 3
        (row,) = payload["data"]
        summaries[row["unit"]] = row
    assert set(summaries) == {"片", "盒", ""}
    assert Decimal(summaries["片"]["avg_price"]) == Decimal("22.6")
    assert Decimal(summaries["盒"]["avg_price"]) == Decimal("226")
    assert summaries[""]["avg_price"] is None
    assert Decimal(summaries["片"]["live_latest_price"]) == Decimal("36")
    assert Decimal(summaries["盒"]["live_latest_price"]) == Decimal("210")
    assert summaries[""]["live_latest_price"] is None

    response = await price_http.get(f"{base}/{code}")
    assert response.status_code == 200
    detail = response.json()["data"]
    assert len(detail["batches"]) == 5
    assert len(detail["live_batches"]) == 3
    yearly = {(row["data_year"], row["unit"]): row for row in detail["years"]}
    assert set(yearly) == {(2024, "片"), (2025, "片"), (2025, "盒"), (2025, "")}
    assert Decimal(yearly[2025, "片"]["avg_price"]) == Decimal("28.25")
    assert Decimal(yearly[2025, "片"]["quantity"]) == Decimal("7")
    assert Decimal(yearly[2025, "盒"]["quantity"]) == Decimal("1")
    assert yearly[2025, ""]["avg_price"] is None
    assert yearly[2025, ""]["quantity"] is None


@pytest.mark.anyio
async def test_material_prices_api_missing_detail_returns_404(price_http):
    response = await price_http.get(
        "/api/v1/procurement/material-prices/not-exist"
    )
    assert response.status_code == 404


class _Session:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


def _session():
    return _Session()
