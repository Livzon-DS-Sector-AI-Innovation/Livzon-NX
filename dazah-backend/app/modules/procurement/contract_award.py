"""从多家报价里决定中标供应商。判断规则不交给模型。"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from app.modules.procurement.schemas import ContractCategory, ContractDraftItem


@dataclass(frozen=True)
class SupplierQuote:
    supplier_name: str
    checked: bool
    items: tuple[ContractDraftItem, ...]
    payment_terms: str = ""
    delivery_terms: str = ""


@dataclass(frozen=True)
class ContractAwardDraft:
    supplier_name: str
    reason: str
    items: tuple[ContractDraftItem, ...]


def choose_awards(
    category: ContractCategory,
    quotes: Sequence[SupplierQuote],
) -> list[ContractAwardDraft]:
    usable = [
        quote
        for quote in quotes
        if quote.supplier_name.strip() and _priced_items(quote.items)
    ]
    if not usable:
        return []
    if category is ContractCategory.hardware:
        return _line_lowest(usable)
    checked = [quote for quote in usable if quote.checked]
    if checked:
        return [
            ContractAwardDraft(
                quote.supplier_name.strip(),
                "标书已勾选中标",
                _priced_items(quote.items),
            )
            for quote in checked
        ]
    winner = min(usable, key=_quote_total)
    return [
        ContractAwardDraft(
            winner.supplier_name.strip(),
            "总价最低中标",
            _priced_items(winner.items),
        )
    ]


def winner_terms(
    quotes: Sequence[SupplierQuote], supplier_name: str
) -> tuple[str, str]:
    target = supplier_name.strip()
    exact = [quote for quote in quotes if quote.supplier_name.strip() == target]
    if len(exact) == 1:
        return exact[0].payment_terms.strip(), exact[0].delivery_terms.strip()
    contained = [
        quote
        for quote in quotes
        if target
        and quote.supplier_name.strip()
        and (target in quote.supplier_name or quote.supplier_name.strip() in target)
    ]
    if len(contained) == 1:
        return contained[0].payment_terms.strip(), contained[0].delivery_terms.strip()
    return "", ""


def contract_lines(
    category: ContractCategory,
    award_items: Sequence[ContractDraftItem],
    requirements: Sequence[ContractDraftItem],
) -> tuple[ContractDraftItem, ...]:
    """固定资产的名称和规格用申购单上的技术要求，单价仍用中标报价。"""
    if category is not ContractCategory.fixed_assets:
        return tuple(award_items)
    if not requirements:
        return tuple(
            item.model_copy(update={"specification": ""}) for item in award_items
        )
    prices = [item.unit_price for item in award_items if item.unit_price is not None]
    units = [item.unit.strip() for item in award_items if item.unit.strip()]
    lines: list[ContractDraftItem] = []
    for index, requirement in enumerate(requirements):
        price = requirement.unit_price
        if price is None and len(requirements) == len(prices):
            price = prices[index]
        elif price is None and len(requirements) == 1 and len(prices) == 1:
            price = prices[0]
        unit = requirement.unit.strip() or (units[0] if len(units) == 1 else "")
        lines.append(
            requirement.model_copy(
                update={
                    "unit_price": price,
                    "unit": unit,
                    "specification": _technical_specification(
                        requirement.specification
                    ),
                }
            )
        )
    return tuple(lines)


def _technical_specification(text: str) -> str:
    pieces = re.split(r"[；;\n]", text)
    kept = [
        piece.strip()
        for piece in pieces
        if piece.strip() and not piece.strip().startswith("申购原因")
    ]
    return "；".join(kept)


def _priced_items(items: Sequence[ContractDraftItem]) -> tuple[ContractDraftItem, ...]:
    return tuple(
        item for item in items if item.name.strip() and item.unit_price is not None
    )


def _quote_total(quote: SupplierQuote) -> Decimal:
    total = Decimal("0")
    for item in _priced_items(quote.items):
        quantity = item.quantity if item.quantity is not None else Decimal("1")
        price = item.unit_price if item.unit_price is not None else Decimal("0")
        total += quantity * price
    return total


def _line_lowest(quotes: Sequence[SupplierQuote]) -> list[ContractAwardDraft]:
    grouped: dict[tuple[str, str], list[tuple[str, ContractDraftItem]]] = {}
    for quote in quotes:
        supplier = quote.supplier_name.strip()
        for item in _priced_items(quote.items):
            key = (item.name.strip(), item.specification.strip())
            grouped.setdefault(key, []).append((supplier, item))
    winners: dict[str, list[ContractDraftItem]] = {}
    for offers in grouped.values():
        prices = [item.unit_price for _, item in offers if item.unit_price is not None]
        lowest = min(prices)
        for supplier, item in offers:
            if item.unit_price == lowest:
                winners.setdefault(supplier, []).append(item)
                break
    return [
        ContractAwardDraft(supplier, "单项最低价中标", tuple(items))
        for supplier, items in winners.items()
    ]
