import { describe, expect, it } from 'vitest'

import {
  formatMoney,
  formatPurchaseItemsTotal,
  formatPurchaseLineTotal,
  formatUnitPrice,
  isPresentDecimal,
  sumMoney,
  sumQuantity,
} from './decimal'

describe('purchasing decimal helpers', () => {
  it('adds currency values without floating-point rounding errors', () => {
    expect(sumMoney(['0.10', '0.20', '¥1,000.00'])).toBe('¥1000.30')
    expect(sumMoney(['9999999999999999.99', '0.02'])).toBe('¥10000000000000000.01')
  })

  it('keeps amounts at cents and unit prices at their available precision', () => {
    expect(formatMoney('9999999999999999.99')).toBe('¥9999999999999999.99')
    expect(formatMoney('1.005')).toBe('¥1.01')
    expect(formatMoney(null)).toBe('¥0.00')
    expect(formatUnitPrice('99999999999999.9999')).toBe('¥99999999999999.9999')
    expect(formatUnitPrice('0.0001')).toBe('¥0.0001')
    expect(formatUnitPrice('12.3400')).toBe('¥12.34')
  })

  it('rounds each operand to four places, then each line to cents before adding', () => {
    expect(formatPurchaseLineTotal({ quantity: '1.00005', unit_price: '100' })).toBe('¥100.01')
    expect(formatPurchaseLineTotal({ quantity: '100', unit_price: '99999999999999.9999' }))
      .toBe('¥9999999999999999.99')
    expect(formatPurchaseItemsTotal([
      { quantity: 1, unit_price: '1.005' },
      { quantity: '1', unit_price: '1.005' },
    ])).toBe('¥2.02')
    expect(formatPurchaseItemsTotal([
      { quantity: '23.0000', unit_price: '123.0000' },
      { quantity: 2, unit_price: 5 },
    ])).toBe('¥2839.00')
    expect(formatPurchaseItemsTotal([null, undefined])).toBe('¥0.00')
  })

  it('preserves the highest quantity precision and trims trailing zeroes', () => {
    expect(sumQuantity(['1.250', 2, '-0.05'])).toBe('3.2')
    expect(sumQuantity(['10', 20])).toBe('30')
  })

  it('distinguishes valid zero values from missing or invalid input', () => {
    expect(isPresentDecimal(0)).toBe(true)
    expect(isPresentDecimal('0.00')).toBe(true)
    expect(isPresentDecimal('not-a-number')).toBe(false)
    expect(isPresentDecimal(null)).toBe(false)
  })
})
