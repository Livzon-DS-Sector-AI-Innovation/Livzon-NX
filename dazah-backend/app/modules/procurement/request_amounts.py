"""Precision and storage bounds for purchase request amounts."""

from decimal import ROUND_HALF_UP, Decimal, localcontext

PURCHASE_OPERAND_LIMIT = Decimal("100000000000000")
_OPERAND_QUANTUM = Decimal("0.0001")
_AMOUNT_LIMIT = Decimal("10000000000000000")
_AMOUNT_QUANTUM = Decimal("0.01")
_PRODUCT_PRECISION = 36  # Two NUMERIC(18, 4) operands.


def _normalize_decimal(
    value: Decimal, quantum: Decimal, limit: Decimal, label: str
) -> Decimal:
    if not value.is_finite():
        raise ValueError(f"{label}无效")
    if not 0 <= value < limit:
        raise ValueError(f"{label}超出允许范围")
    with localcontext(prec=_PRODUCT_PRECISION):
        rounded = value.quantize(quantum, rounding=ROUND_HALF_UP)
    if rounded >= limit:
        raise ValueError(f"{label}超出允许范围")
    return rounded


def normalize_purchase_operand(value: Decimal, label: str) -> Decimal:
    return _normalize_decimal(value, _OPERAND_QUANTUM, PURCHASE_OPERAND_LIMIT, label)


def normalize_purchase_amount(value: Decimal, label: str) -> Decimal:
    return _normalize_decimal(value, _AMOUNT_QUANTUM, _AMOUNT_LIMIT, label)


def calculate_purchase_line_amount(quantity: Decimal, unit_price: Decimal) -> Decimal:
    if not quantity.is_finite() or not unit_price.is_finite():
        raise ValueError("明细金额无效")
    with localcontext(prec=_PRODUCT_PRECISION):
        amount = quantity * unit_price
    return normalize_purchase_amount(amount, "明细金额")
