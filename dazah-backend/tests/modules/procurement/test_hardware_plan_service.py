"""五金月计划库存核对：按物料编码汇总、建议采购数量、单位不一致不抵扣。"""

import datetime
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
    HardwarePlanGroupRow,
    HardwarePlanRecognizedBy,
    HardwarePlanStockStatus,
)
from app.modules.warehouse.public_api import HardwareStockLocation, HardwareStockLookup

SYNCED_AT = datetime.datetime(2026, 11, 30, 0, 18, tzinfo=datetime.UTC)
COLUMNS = (
    HardwarePlanColumn(key="c1", index=0, title="物料编码"),
    HardwarePlanColumn(key="c2", index=1, title="物料描述"),
)
ENOUGH = HardwarePlanStockStatus.ENOUGH
PARTIAL = HardwarePlanStockStatus.PARTIAL
NO_STOCK = HardwarePlanStockStatus.NO_STOCK
UNIT_MISMATCH = HardwarePlanStockStatus.UNIT_MISMATCH
UNVERIFIED = HardwarePlanStockStatus.UNVERIFIED


def _item(
    code: str,
    name: str,
    *,
    spec: str = "",
    unit: str = "套",
    department: str = "一车间",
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


def _location(
    code: str,
    quantity: str,
    *,
    page_key: str = "hardware-summary",
    location: str = "五金",
    unit: str = "套",
) -> HardwareStockLocation:
    return HardwareStockLocation(
        page_key=page_key,
        location=location,
        material_code=code,
        quantity=Decimal(quantity),
        unit=unit,
    )


def _install(
    monkeypatch: pytest.MonkeyPatch,
    items: list[HardwarePlanItem],
    *,
    locations: tuple[HardwareStockLocation, ...] = (),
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
    lookup = HardwareStockLookup(
        locations=locations,
        codes_by_name=codes_by_name or {},
        synced_at=synced_at,
        unsynced_pages=(),
        unsynced_locations=("热动站",),
    )
    stock = AsyncMock(return_value=lookup)
    monkeypatch.setattr(
        service.warehouse_public_api,
        "get_hardware_stock_by_material_codes",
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


async def test_same_code_from_two_departments_groups_into_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = await _check(
        monkeypatch,
        [
            _item(
                "51017215",
                "钢卷尺,5m",
                unit="把",
                department="污水处理车间",
                row_number=2,
                quantity="5",
            ),
            _item(
                "51017215",
                "钢卷尺,5m",
                unit="把",
                department="动力科",
                row_number=3,
                quantity="5",
            ),
            _item("51015801", "机封,109-20", row_number=4, quantity="2"),
        ],
        locations=(_location("51017215", "20", unit="把"),),
    )

    assert result.total_rows == 3
    assert result.group_count == 2
    group = result.rows[0]
    assert isinstance(group, HardwarePlanGroupRow)
    assert group.material_code == "51017215"
    assert group.requested_quantity == Decimal("10")
    assert group.departments == ["污水处理车间", "动力科"]
    assert group.row_numbers == [2, 3]
    assert group.stock_total == Decimal("20")
    # 库存 20 ≥ 请购 10：库存充足，建议采购 0
    assert (group.stock_status, group.suggested_purchase) == (ENOUGH, Decimal("0"))
    assert "库存充足" in group.stock_remark
    assert "五金 20把" in group.stock_remark
    assert result.enough_groups == 1
    assert result.no_stock_groups == 1


async def test_partial_stock_suggests_the_difference(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = await _check(
        monkeypatch,
        [
            _item(
                "51019228",
                "机封,109-18",
                department="污水处理车间",
                row_number=2,
                quantity="5",
            ),
        ],
        locations=(
            _location("51019228", "2"),
            _location(
                "51019228", "1", page_key="hardware-103-workshop", location="103车间"
            ),
        ),
    )

    group = result.rows[0]
    assert (group.stock_status, group.suggested_purchase) == (PARTIAL, Decimal("2"))
    assert group.stock_total == Decimal("3")
    assert "五金 2套、103车间 1套（合计 3套）" in group.stock_remark
    assert "建议采购 2套" in group.stock_remark
    assert result.partial_groups == 1


async def test_no_stock_suggests_the_full_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = await _check(
        monkeypatch,
        [_item("51015801", "机封,109-20", row_number=2, quantity="3")],
    )

    group = result.rows[0]
    assert (group.stock_status, group.suggested_purchase) == (NO_STOCK, Decimal("3"))
    assert group.stock_locations == []
    assert group.stock_remark.startswith("无库存")


async def test_plan_unit_different_from_stock_unit_is_not_offset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """计划「套」库存「片」：不能相减，建议按原计划采购。"""
    result = await _check(
        monkeypatch,
        [_item("51120044", "计量泵隔膜片", unit="套", row_number=2, quantity="2")],
        locations=(_location("51120044", "8", unit="片"),),
    )

    group = result.rows[0]
    assert (group.stock_status, group.suggested_purchase) == (
        UNIT_MISMATCH,
        Decimal("2"),
    )
    assert "单位不一致" in group.stock_remark
    assert result.unit_mismatch_groups == 1


async def test_stock_units_differing_between_locations_is_not_offset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = await _check(
        monkeypatch,
        [_item("51019228", "机封,109-18", row_number=2, quantity="4")],
        locations=(
            _location("51019228", "2", unit="套"),
            _location(
                "51019228",
                "3",
                page_key="hardware-others",
                location="其它",
                unit="个",
            ),
        ),
    )

    group = result.rows[0]
    assert group.stock_status == UNIT_MISMATCH
    assert group.stock_total is None
    assert group.suggested_purchase == Decimal("4")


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
    assert "未核对" in group.stock_remark
    assert result.unverified_groups == 1


async def test_unique_name_match_offsets_stock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = await _check(
        monkeypatch,
        [_item("", "无缝碳钢管", spec="∅60*5.5mm", row_number=2, quantity="10")],
        locations=(_location("51000001", "4"),),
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
        locations=(_location("51019228", "1"),),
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
    # 无编码行的说明候选：物料描述本身（无规格时不拼接）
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
        "get_hardware_stock_by_material_codes",
        AsyncMock(
            return_value=HardwareStockLookup(
                locations=(),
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
    assert result.title == "2026年12月各部门五金申购计划汇总"
    assert result.period == "2026-12"
    assert result.recognized_by is HardwarePlanRecognizedBy.RULE
    assert result.unsynced_locations == ["仓库"]
