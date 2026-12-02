import type { PurchaseRequestItemInput } from '@/types/purchasing'

type DecimalInput = string | number | null | undefined
type PurchaseAmountItem = Pick<PurchaseRequestItemInput, 'quantity' | 'unit_price'>

type ParsedDecimal = {
  sign: bigint
  integer: string
  fraction: string
}

const ZERO = BigInt(0)
const ONE = BigInt(1)
const NEGATIVE_ONE = BigInt(-1)
const MONEY_SCALE = 2
const OPERAND_SCALE = 4
const PRODUCT_TO_CENTS = BigInt(10 ** (2 * OPERAND_SCALE - MONEY_SCALE))
const HALF_CENT = PRODUCT_TO_CENTS / BigInt(2)

function parseDecimal(value: DecimalInput): ParsedDecimal | null {
  if (value === null || value === undefined || value === '') return null

  const normalized = String(value).replace(/[¥￥,\s]/g, '')
  const match = normalized.match(/^(-?)(\d+)(?:\.(\d+))?$/)
  if (!match) return null

  return {
    sign: match[1] === '-' ? NEGATIVE_ONE : ONE,
    integer: match[2],
    fraction: match[3] ?? '',
  }
}

function decimalToScaledInt(
  value: DecimalInput,
  scale: number,
  rounding: 'truncate' | 'half-up' = 'truncate',
): bigint {
  const parsed = parseDecimal(value)
  if (!parsed) return ZERO

  const fraction = parsed.fraction.padEnd(scale, '0').slice(0, scale)
  const magnitude = BigInt(`${parsed.integer}${fraction}`)
  const roundUp = rounding === 'half-up' && (parsed.fraction[scale] ?? '0') >= '5'
  return parsed.sign * (roundUp ? magnitude + ONE : magnitude)
}

function maxFractionLength(values: DecimalInput[], fallbackScale: number) {
  return values.reduce<number>((maxScale, value) => {
    const parsed = parseDecimal(value)
    if (!parsed) return maxScale
    return Math.max(maxScale, parsed.fraction.length)
  }, fallbackScale)
}

function formatScaledInt(value: bigint, scale: number, minimumScale = scale) {
  const sign = value < ZERO ? '-' : ''
  const absoluteText = (value < ZERO ? -value : value).toString().padStart(scale + 1, '0')
  const integer = scale > 0 ? absoluteText.slice(0, -scale) || '0' : absoluteText
  const fullFraction = scale > 0 ? absoluteText.slice(-scale) : ''
  const fraction = fullFraction.slice(0, minimumScale)
    + fullFraction.slice(minimumScale).replace(/0+$/, '')
  return `${sign}${integer}${fraction ? `.${fraction}` : ''}`
}

function formatCents(cents: bigint) {
  return `¥${formatScaledInt(cents, MONEY_SCALE)}`
}

export function formatMoney(value: DecimalInput) {
  return formatCents(decimalToScaledInt(value, MONEY_SCALE, 'half-up'))
}

export function formatUnitPrice(value: DecimalInput) {
  const scaled = decimalToScaledInt(value, OPERAND_SCALE, 'half-up')
  return `¥${formatScaledInt(scaled, OPERAND_SCALE, MONEY_SCALE)}`
}

export function sumMoney(values: DecimalInput[]) {
  const total = values.reduce<bigint>(
    (sum, value) => sum + decimalToScaledInt(value, MONEY_SCALE),
    ZERO
  )
  return formatCents(total)
}

function purchaseLineCents(item?: PurchaseAmountItem | null) {
  const quantity = decimalToScaledInt(item?.quantity, OPERAND_SCALE, 'half-up')
  const unitPrice = decimalToScaledInt(item?.unit_price, OPERAND_SCALE, 'half-up')
  const product = quantity * unitPrice
  // Both operands are stored at four decimals, then each line rounds to cents.
  return product < ZERO
    ? (product - HALF_CENT) / PRODUCT_TO_CENTS
    : (product + HALF_CENT) / PRODUCT_TO_CENTS
}

export function formatPurchaseLineTotal(item?: PurchaseAmountItem | null) {
  return formatCents(purchaseLineCents(item))
}

export function formatPurchaseItemsTotal(
  items?: readonly (PurchaseAmountItem | null | undefined)[] | null,
) {
  return formatCents((items ?? []).reduce((sum, item) => sum + purchaseLineCents(item), ZERO))
}

export function sumQuantity(values: DecimalInput[]) {
  const scale = maxFractionLength(values, 0)
  const total = values.reduce<bigint>(
    (sum, value) => sum + decimalToScaledInt(value, scale),
    ZERO
  )
  return formatScaledInt(total, scale, 0)
}

export function isPresentDecimal(value: DecimalInput) {
  return parseDecimal(value) !== null
}
