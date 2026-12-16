from decimal import Decimal

from app.modules.procurement.contract_award import (
    SupplierQuote,
    choose_awards,
    contract_lines,
    winner_terms,
)
from app.modules.procurement.schemas import ContractCategory, ContractDraftItem


def _item(name: str, price: str, specification: str = "") -> ContractDraftItem:
    return ContractDraftItem(
        name=name,
        specification=specification,
        quantity=Decimal("1"),
        unit="个",
        unit_price=Decimal(price),
    )


def _quote(
    name: str,
    items: list[ContractDraftItem],
    *,
    checked: bool = False,
) -> SupplierQuote:
    return SupplierQuote(name, checked, tuple(items))


def test_hardware_awards_each_line_to_the_lowest_unit_price() -> None:
    awards = choose_awards(
        ContractCategory.hardware,
        [
            _quote("甲公司", [_item("螺栓", "2.00"), _item("螺母", "1.50")]),
            _quote("乙公司", [_item("螺栓", "1.80"), _item("螺母", "1.80")]),
        ],
    )
    by_supplier = {
        award.supplier_name: [item.name for item in award.items] for award in awards
    }
    assert by_supplier == {"乙公司": ["螺栓"], "甲公司": ["螺母"]}
    assert {award.reason for award in awards} == {"单项最低价中标"}


def test_hardware_tie_keeps_the_first_supplier() -> None:
    awards = choose_awards(
        ContractCategory.hardware,
        [
            _quote("甲公司", [_item("垫片", "1.00", "M8")]),
            _quote("乙公司", [_item("垫片", "1.00", "M8")]),
        ],
    )
    assert len(awards) == 1
    assert awards[0].supplier_name == "甲公司"


def test_checked_supplier_wins_even_when_another_total_is_lower() -> None:
    awards = choose_awards(
        ContractCategory.fixed_assets,
        [
            _quote("甲公司", [_item("冷干机", "100")]),
            _quote("乙公司", [_item("冷干机", "80")], checked=True),
        ],
    )
    assert [award.supplier_name for award in awards] == ["乙公司"]
    assert awards[0].reason == "标书已勾选中标"


def test_fixed_asset_lines_use_purchase_requirements_and_winning_price() -> None:
    lines = contract_lines(
        ContractCategory.fixed_assets,
        [_item("明渠流量计", "11000", "OPTIWAVE1530")],
        [
            ContractDraftItem(
                name="流量计",
                specification="分体式明渠流量计；申购原因：污水车间新增；巴歇尔槽长 8m",
                quantity=Decimal("1"),
                unit="台",
            )
        ],
    )
    assert len(lines) == 1
    assert lines[0].name == "流量计"
    assert "巴歇尔槽" in lines[0].specification
    assert "申购原因" not in lines[0].specification
    assert "OPTIWAVE" not in lines[0].specification
    assert lines[0].unit_price == Decimal("11000")


def test_winner_payment_terms_come_from_the_awarded_supplier() -> None:
    quotes = [
        SupplierQuote(
            "甲公司",
            False,
            (_item("流量计", "19000"),),
            "预付30%，到付60%",
        ),
        SupplierQuote(
            "科隆测量仪器（上海）有限公司",
            True,
            (_item("流量计", "11000"),),
            "到货前付款100%",
        ),
    ]
    payment, _delivery = winner_terms(quotes, "科隆测量仪器（上海）有限公司")
    assert payment == "到货前付款100%"


def test_lowest_total_wins_when_nobody_is_checked() -> None:
    awards = choose_awards(
        ContractCategory.raw_materials,
        [
            _quote("甲公司", [_item("原料", "30", "A"), _item("原料", "20", "B")]),
            _quote("乙公司", [_item("原料", "40", "A"), _item("原料", "15", "B")]),
        ],
    )
    assert [award.supplier_name for award in awards] == ["甲公司"]
    assert awards[0].reason == "总价最低中标"
