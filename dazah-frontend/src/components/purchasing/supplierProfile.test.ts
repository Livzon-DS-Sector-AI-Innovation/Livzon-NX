import { describe, expect, it } from 'vitest'
import type { SupplierResponse } from '@/types/purchasing'
import { supplierProfileForm, supplierProfileValue } from './supplierProfile'

describe('supplierProfile', () => {
  it('reads a typed field and falls back to the raw column label', () => {
    const record = {
      supplier_name: ' 科隆 ',
      raw_data: { 供应商编码: 'S1', 联系人: '' },
    } as unknown as SupplierResponse
    expect(supplierProfileValue(record, 'supplier_name')).toBe('科隆')
    expect(supplierProfileValue(record, 'supplier_code')).toBe('S1')
    expect(supplierProfileValue(record, 'contact_name')).toBe('')
    expect(supplierProfileForm(record).supplier_name).toBe('科隆')
  })
})
