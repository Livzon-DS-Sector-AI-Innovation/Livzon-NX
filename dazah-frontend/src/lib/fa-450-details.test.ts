import { describe, expect, it } from 'vitest'
import type { FermentationRecord } from '@/types/fermentation'
import { mergeFa450Batches } from './fa-450-details'
import { FA_450_TEMPLATE } from './fa-450-template'

const record: FermentationRecord = {
  id: 'manual-1',
  batch_no: 'FA-1',
  product_name: 'L-苯丙氨酸',
  fermenter: '302A',
  entry_date: '2026-12-01',
  status: 'completed',
  tank_yield: 20,
  created_at: '2026-12-01',
  updated_at: '2026-12-01',
}

const actual = {
  batch_no: 'FA-1',
  discharge_tank: '303A',
  dump_date: '2026-12-05',
  inoculated_at: null,
  dumped_at: null,
  yield_kg: 0,
}

describe('mergeFa450Batches', () => {
  it('shows actual-only batches with a discharge tank and without an assumed fermenter', () => {
    expect(mergeFa450Batches([], [actual])).toMatchObject([
      { batch_no: 'FA-1', fermenter: null, status: 'completed', tank_yield: 0, actual },
    ])
  })

  it('adds measured data to an exact unique batch while preserving the manual record', () => {
    expect(mergeFa450Batches([record], [actual])).toMatchObject([
      { record, actual, fermenter: '302A', tank_yield: 0, discharge_date: '2026-12-05' },
    ])
  })

  it('keeps ambiguous manual batches separate from the measured data', () => {
    const rows = mergeFa450Batches([record, { ...record, id: 'manual-2' }], [actual])
    expect(rows).toHaveLength(3)
    expect(rows.filter(row => row.record && row.actual)).toHaveLength(0)
  })
})
describe('FA_450_TEMPLATE', () => {
  it('preserves all original fields in each worksheet and keeps same-named fields distinct', () => {
    const sections = Object.values(FA_450_TEMPLATE)
    expect(sections.map(({ groups }) => groups.flatMap(group => Object.keys(group.fields)).length))
      .toEqual([57, 42, 12, 16, 12])
    expect(FA_450_TEMPLATE.summary.groups[2].fields).toMatchObject({ AI: 'C', AM: '合计' })
    expect(FA_450_TEMPLATE.summary.groups[6].fields).toMatchObject({ AY: 'C', AZ: 'D', BA: 'E' })
    expect(FA_450_TEMPLATE.materials.groups[1].fields.G).toBe('备注')
    expect(FA_450_TEMPLATE.materials.groups[2].fields.P).toBe('备注')
    expect(FA_450_TEMPLATE.handoff.groups[1].fields.C).toBe('C')
    expect(FA_450_TEMPLATE.handoff.groups[2].fields.G).toBe('C')
  })
})
