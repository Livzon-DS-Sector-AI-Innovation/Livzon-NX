"""五金月计划库存核对：按物料编码汇总，按入库日期分桶抵扣，给出建议采购数量。

抵扣口径（用户 2026-12-01 确认）：近 1 个月入库的批次不参与；1~3 个月的批次只与
申报车间对齐；超 3 个月的批次当全厂总库存。无库存行不写字。
"""

import datetime
import time
from decimal import Decimal
from typing import cast
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.procurement import hardware_plan_service as service
from app.modules.procurement.error_contract import (
    ProcurementErrorCode,
    ProcurementOperationError,
)
from app.modules.procurement.hardware_plan_parser import (
    HardwarePlanColumn,
    HardwarePlanItem,
    HardwarePlanTable,
)
from app.modules.procurement.schemas import (
    HardwarePlanCheckResult,
    HardwarePlanRecognizedBy,
    HardwarePlanStockStatus,
)
from app.modules.warehouse.public_api import (
    HardwareStockLot,
    HardwareStockLotLookup,
)

SYNCED_AT = datetime.datetime(2026, 12, 1, 0, 18, tzinfo=datetime.UTC)
COLUMNS = (
    HardwarePlanColumn(key="c1", index=0, title="物料编码"),
    HardwarePlanColumn(key="c2", index=1, title="物料描述"),
)
ENOUGH = HardwarePlanStockStatus.ENOUGH
PARTIAL = HardwarePlanStockStatus.PARTIAL
NO_STOCK = HardwarePlanStockStatus.NO_STOCK
UNIT_MISMATCH = HardwarePlanStockStatus.UNIT_MISMATCH
UNVERIFIED = HardwarePlanStockStatus.UNVERIFIED

NOW_MS = int(time.time() * 1000)
DAY_MS = 24 * 60 * 60 * 1000


def _lot(
    code: str,
    quantity: str,
    *,
    page_key: str = "hardware-201-2-workshop",
    location: str = "201-2车间",
    unit: str = "套",
    days_ago: int | None = 60,
    name: str = "",
) -> HardwareStockLot:
    inbound_ms = None if days_ago is None else NOW_MS - days_ago * DAY_MS
    return HardwareStockLot(
        page_key=page_key,
        location=location,
        material_code=code,
        quantity=Decimal(quantity),
        unit=unit,
        material_name=name,
        inbound_ms=inbound_ms,
    )


def _item(
    code: str,
    name: str,
    *,
    spec: str = "",
    unit: str = "套",
    department: str = "201二车间（MC）",
    row_number: int,
    quantity: str | None = "1",
) -> HardwarePlanItem:
    return HardwarePlanItem(
        row_number=row_number,
        cells={"c1": code, "c2": name},
        material_code=code,
        material_name=name,
        spec=spec,
        unit=unit,
        department=department,
        quantity=Decimal(quantity) if quantity is not None else None,
    )


def _install(
    monkeypatch: pytest.MonkeyPatch,
    items: list[HardwarePlanItem],
    *,
    lots: tuple[HardwareStockLot, ...] = (),
    codes_by_name: dict[str, tuple[str, ...]] | None = None,
    synced_at: datetime.datetime | None = SYNCED_AT,
) -> AsyncMock:
    table = HardwarePlanTable(
        sheet_name="五金",
        title="",
        period=None,
        header_row=1,
        columns=COLUMNS,
        items=tuple(items),
        recognized_by="rule",
    )
    monkeypatch.setattr(service, "parse_hardware_plan", AsyncMock(return_value=table))
    lookup = HardwareStockLotLookup(
        lots=lots,
        codes_by_name=codes_by_name or {},
        synced_at=synced_at,
        unsynced_pages=(),
        unsynced_locations=("热动站",),
    )
    stock = AsyncMock(return_value=lookup)
    monkeypatch.setattr(
        service.warehouse_public_api,
        "get_hardware_stock_lots_by_material_codes",
        stock,
    )
    return stock


async def _check(
    monkeypatch: pytest.MonkeyPatch,
    items: list[HardwarePlanItem],
    **options: object,
) -> HardwarePlanCheckResult:
    _install(monkeypatch, items, **options)  # type: ignore[arg-type]
    # 解析和仓储读取都已替换，会话对象不会被使用。
    return await service.check_hardware_plan(
        cast(AsyncSession, None),
        content=b"workbook",
        extension=".xlsx",
        file_name="plan.xlsx",
    )


async def test_same_workshop_recent_stock_offsets_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """本车间 1~3 个月的批次正常抵扣。"""
    result = await _check(
        monkeypatch,
        [_item("51019228", "机封,109-18", row_number=2, quantity="5")],
        lots=(
            _lot("51019228", "3", days_ago=60, name="机封,109-18"),
            _lot("51019228", "2", days_ago=10),  # 近 1 个月：不参与
        ),
    )

    group = result.rows[0]
    assert (group.stock_status, group.suggested_purchase) == (PARTIAL, Decimal("2"))
    assert group.stock_total == Decimal("3")
    assert "201-2车间 3套" in group.stock_remark
    assert "抵扣后还需采购 2套" in group.stock_remark


async def test_aged_stock_from_other_workshops_counts_plant_wide(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """超 3 个月的批次当全厂总库存：非本车间的也参与抵扣。"""
    result = await _check(
        monkeypatch,
        [_item("51018210", "机封,109-30", row_number=2, quantity="5")],
        lots=(
            _lot(
                "51018210",
                "2",
                page_key="hardware-103-workshop",
                location="103车间",
                days_ago=120,
            ),
            _lot(
                "51018210",
                "4",
                page_key="hardware-others",
                location="其它",
                days_ago=150,
            ),
        ),
    )

    group = result.rows[0]
    assert (group.stock_status, group.suggested_purchase) == (ENOUGH, Decimal("0"))
    assert "超3个月库存（全厂）合计 6套" in group.stock_remark
    assert "无需采购" in group.stock_remark


async def test_department_alignment_blocks_other_workshop_recent_stock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """201-2 申报的只对齐 201-2 子表：其它车间 1~3 个月的批次不参与。"""
    result = await _check(
        monkeypatch,
        [
            _item(
                "51018209",
                "机封,109-25",
                department="201二车间（MC）",
                row_number=2,
                quantity="5",
            ),
        ],
        lots=(
            _lot(
                "51018209",
                "9",
                page_key="hardware-103-workshop",
                location="103车间",
                days_ago=60,
            ),
        ),
    )

    group = result.rows[0]
    # 唯一批次在其它车间且只有 1~3 个月：不参与抵扣 → 视同无库存
    assert (group.stock_status, group.suggested_purchase) == (NO_STOCK, Decimal("5"))
    assert group.stock_remark == "无库存"


async def test_mixed_department_and_plant_wide_buckets_offset_together(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """多部门组：各部门的中期货 + 全厂老库存一起抵扣，备注写全厂合计口径。"""
    result = await _check(
        monkeypatch,
        [
            _item(
                "51069308",
                "隔膜垫,DN15卫生级",
                unit="片",
                department="101二车间",
                row_number=2,
                quantity="100",
            ),
            _item(
                "51069308",
                "隔膜垫,DN15卫生级",
                unit="片",
                department="103车间",
                row_number=3,
                quantity="200",
            ),
        ],
        lots=(
            _lot(
                "51069308",
                "80",
                page_key="hardware-101-2-workshop",
                location="101-2车间",
                unit="片",
                days_ago=45,
            ),
            _lot(
                "51069308",
                "60",
                page_key="hardware-203-workshop",
                location="203车间",
                unit="片",
                days_ago=120,
            ),
            _lot(
                "51069308",
                "30",
                page_key="hardware-203-workshop",
                location="203车间",
                unit="片",
                days_ago=10,
            ),
        ),
    )

    group = result.rows[0]
    assert group.requested_quantity == Decimal("300")
    assert (group.stock_status, group.suggested_purchase) == (PARTIAL, Decimal("160"))
    # 101-2 车间的 1~3 个月批次对齐 101 二车间（80 片）；203 车间 60 片是超 3 个月
    # 老库存，全厂通用；30 片是近 1 个月入库，不参与。300 − 140 = 160。
    assert "101-2车间 80片" in group.stock_remark
    assert "超3个月库存（全厂）合计 60片" in group.stock_remark
    assert "全厂合计请购 300片" in group.stock_remark
    assert "抵扣后还需采购 160片" in group.stock_remark


async def test_missing_inbound_date_counts_as_department_stock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """入库日期缺失的批次保守按本车间中期货处理。"""
    result = await _check(
        monkeypatch,
        [_item("51015533", "恒温磁力搅拌器", row_number=2, quantity="5")],
        lots=(_lot("51015533", "2", days_ago=None),),
    )

    group = result.rows[0]
    assert (group.stock_status, group.suggested_purchase) == (PARTIAL, Decimal("3"))
    assert "201-2车间 2套" in group.stock_remark


async def test_unit_mismatched_stock_is_never_offset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = await _check(
        monkeypatch,
        [_item("51120044", "计量泵隔膜片", unit="套", row_number=2, quantity="2")],
        lots=(
            _lot("51120044", "8", unit="片", days_ago=60),
            _lot("51120044", "5", unit="个", days_ago=120),
        ),
    )

    group = result.rows[0]
    assert (group.stock_status, group.suggested_purchase) == (
        UNIT_MISMATCH,
        Decimal("2"),
    )
    assert "单位不一致" in group.stock_remark
    assert result.unit_mismatch_groups == 1


async def test_unit_mismatched_stock_is_excluded_when_usable_stock_exists(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = await _check(
        monkeypatch,
        [_item("51018211", "机封,109-35", row_number=2, quantity="10")],
        lots=(
            _lot("51018211", "7", days_ago=120),
            _lot("51018211", "6", unit="个", days_ago=120),
        ),
    )

    group = result.rows[0]
    assert (group.stock_status, group.suggested_purchase) == (PARTIAL, Decimal("3"))
    assert "合计 7套" in group.stock_remark


async def test_unverified_when_no_code_and_name_is_ambiguous(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = await _check(
        monkeypatch,
        [_item("", "柔性石墨环", row_number=2, quantity="6")],
        codes_by_name={"柔性石墨环": ("51000002", "51000003")},
    )

    group = result.rows[0]
    assert (group.stock_status, group.suggested_purchase) == (UNVERIFIED, Decimal("6"))
    assert group.stock_remark == "未核对：无物料编码"


async def test_unique_name_match_offsets_stock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = await _check(
        monkeypatch,
        [_item("", "无缝碳钢管", spec="∅60*5.5mm", row_number=2, quantity="10")],
        lots=(_lot("51000001", "4", days_ago=100),),
        codes_by_name={"无缝碳钢管,∅60*5.5mm": ("51000001",)},
    )

    group = result.rows[0]
    assert (group.stock_status, group.suggested_purchase) == (PARTIAL, Decimal("6"))
    assert group.matched_code == "51000001"
    assert group.match_type == "name"
    assert "按物料描述匹配编码 51000001" in group.stock_remark


async def test_missing_quantity_in_a_row_blocks_the_sum(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = await _check(
        monkeypatch,
        [
            _item("51019228", "机封,109-18", row_number=2, quantity="5"),
            _item(
                "51019228",
                "机封,109-18",
                department="二车间",
                row_number=3,
                quantity=None,
            ),
        ],
        lots=(_lot("51019228", "1", days_ago=60),),
    )

    group = result.rows[0]
    assert group.requested_quantity is None
    assert group.suggested_purchase is None
    assert "请购数量缺失" in group.stock_remark


async def test_warehouse_receives_codes_and_name_candidates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stock = _install(
        monkeypatch,
        [
            _item("51019228", "机封,109-18", spec="109-18", row_number=2, quantity="5"),
            _item("", "柔性石墨环", row_number=3, quantity="6"),
        ],
    )
    await service.check_hardware_plan(
        cast(AsyncSession, None),
        content=b"workbook",
        extension=".xlsx",
        file_name="plan.xlsx",
    )

    kwargs = stock.await_args.kwargs
    assert kwargs["material_codes"] == {"51019228"}
    assert kwargs["material_names"] == {"柔性石墨环"}


async def test_raises_when_warehouse_stock_is_not_synced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ProcurementOperationError) as excinfo:
        await _check(
            monkeypatch,
            [_item("51019228", "机封,109-18", row_number=2, quantity="5")],
            synced_at=None,
        )

    assert excinfo.value.status == 503
    assert excinfo.value.code is ProcurementErrorCode.HARDWARE_STOCK_NOT_SYNCED


async def test_result_carries_file_and_period_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = HardwarePlanTable(
        sheet_name="五金",
        title="2026年12月各部门五金申购计划汇总",
        period="2026-12",
        header_row=4,
        columns=COLUMNS,
        items=(
            _item("51019228", "机封,109-18", row_number=5, quantity="5"),
        ),
        recognized_by="rule",
    )
    monkeypatch.setattr(service, "parse_hardware_plan", AsyncMock(return_value=table))
    monkeypatch.setattr(
        service.warehouse_public_api,
        "get_hardware_stock_lots_by_material_codes",
        AsyncMock(
            return_value=HardwareStockLotLookup(
                lots=(),
                codes_by_name={},
                synced_at=SYNCED_AT,
                unsynced_pages=("hardware-warehouse",),
                unsynced_locations=("仓库",),
            )
        ),
    )

    result = await service.check_hardware_plan(
        cast(AsyncSession, None),
        content=b"workbook",
        extension=".xlsx",
        file_name="12月.xlsx",
    )

    assert result.file_name == "12月.xlsx"
    assert result.sheet_name == "五金"
    assert result.period == "2026-12"
    assert result.recognized_by is HardwarePlanRecognizedBy.RULE
    assert result.unsynced_locations == ["仓库"]


def test_department_stock_page_key_unmatched_departments() -> None:
    """非车间且无地点词的部门、102 二车间（兽药制剂）→ 无子表页面键。"""
    assert service.department_stock_page_key("采购部") is None
    assert service.department_stock_page_key("102二车间（兽药制剂）") is None
    # 正例保持：地点词与序号车间各命中一次
    assert (
        service.department_stock_page_key("污水处理站")
        == "hardware-wastewater"
    )
    assert (
        service.department_stock_page_key("201二车间")
        == "hardware-201-2-workshop"
    )


def test_bucket_lots_skips_quantity_missing_lots() -> None:
    """结存量解析失败的批次（quantity=None）不参与任何抵扣桶。"""
    from app.modules.warehouse.public_api import HardwareStockLot

    lots = [
        HardwareStockLot(
            page_key="hardware-201-1-workshop",
            location="201-1车间",
            material_code="HW-001",
            quantity=None,
            unit="个",
            material_name="六角螺栓",
            inbound_ms=None,
        ),
        HardwareStockLot(
            page_key="hardware-201-1-workshop",
            location="201-1车间",
            material_code="HW-001",
            quantity=Decimal("4"),
            unit="个",
            material_name="六角螺栓",
            inbound_ms=int(time.time() * 1000) - 45 * 24 * 3600 * 1000,
        ),
    ]
    buckets = service._bucket_lots(lots, "个", {"hardware-201-1-workshop"})
    assert buckets.has_usable is True
    assert sum(buckets.department_aged.values(), Decimal(0)) == Decimal("4")
    assert buckets.plant_wide_aged == Decimal(0)
    assert buckets.mismatch_total == Decimal(0)


def test_bucket_lots_skips_zero_quantity_lots() -> None:
    """已领完的批次（结存 0 或负数）不参与抵扣，也不置位有库存。"""
    from app.modules.warehouse.public_api import HardwareStockLot

    lots = [
        HardwareStockLot(
            page_key="hardware-201-1-workshop",
            location="201-1车间",
            material_code="HW-001",
            quantity=Decimal("0"),
            unit="个",
            material_name="六角螺栓",
            inbound_ms=int(time.time() * 1000) - 45 * 24 * 3600 * 1000,
        ),
        HardwareStockLot(
            page_key="hardware-201-1-workshop",
            location="201-1车间",
            material_code="HW-001",
            quantity=Decimal("-2"),
            unit="个",
            material_name="六角螺栓",
            inbound_ms=int(time.time() * 1000) - 100 * 24 * 3600 * 1000,
        ),
        HardwareStockLot(
            page_key="hardware-201-1-workshop",
            location="201-1车间",
            material_code="HW-001",
            quantity=Decimal("3"),
            unit="个",
            material_name="六角螺栓",
            inbound_ms=int(time.time() * 1000) - 45 * 24 * 3600 * 1000,
        ),
    ]
    buckets = service._bucket_lots(lots, "个", {"hardware-201-1-workshop"})
    assert buckets.has_usable is True
    assert sum(buckets.department_aged.values(), Decimal(0)) == Decimal("3")
    assert buckets.plant_wide_aged == Decimal(0)


async def test_all_zero_lots_report_no_stock(monkeypatch: pytest.MonkeyPatch) -> None:
    """台账只剩 0 结存批次时，结论应为无库存而不是有库存。"""
    result = await _check(
        monkeypatch,
        [_item("51019228", "机封,109-18", row_number=2, quantity="5")],
        lots=(_lot("51019228", "0", days_ago=100),),
    )
    group = result.rows[0]
    assert group.stock_status == NO_STOCK
    assert group.stock_remark == "无库存"
    assert group.suggested_purchase == Decimal("5")
