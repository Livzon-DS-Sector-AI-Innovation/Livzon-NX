import { describe, expect, it } from 'vitest'
import type { Fa450Batch } from './fa-450-details'
import { describeFa450Field } from './fa450-dictionary'
import { fa450Review, fa450HandoffCheck, indexFa450Rows, withFa450SourceBatches, type Fa450SourceRow } from './fa450-source'

const source = (section: Fa450SourceRow['section'], batch: string, values: Record<string, string>): Fa450SourceRow =>
  ({ section, row: 4, batch, values, formulas: {} })

describe('450 workbook relationships', () => {
  it('only uses an explicit unique discharge batch number on handoff rows', () => {
    const summary = source('summary', 'A-1', { BE: 'OUT-2' })
    const handoff = source('handoff', 'OUT-2', { K: '14' })
    expect(indexFa450Rows([summary, handoff]).get('A-1')).toEqual([summary, handoff])
    const ambiguous = indexFa450Rows([summary, handoff, source('summary', 'A-3', { BE: 'OUT-2' })])
    expect(ambiguous.get('OUT-2')).toEqual([handoff])
  })

  it('keeps unlinked source batches and attaches a reviewed mapping exactly once', () => {
    const system: Fa450Batch = { id: 'sys-1', batch_no: 'FA-1', fermenter: null }
    const rows = indexFa450Rows([source('analysis', '304A-2', {})])
    expect(withFa450SourceBatches([system], rows, {})).toHaveLength(2)
    expect(withFa450SourceBatches([system], rows, { 'FA-1': '304A-2' })).toEqual([
      { ...system, sourceBatch: '304A-2' },
    ])
  })

  it('keeps zero, calculates a kg difference, and avoids adding ambiguous rows', () => {
    const summary = source('summary', 'A-1', { BC: '0', BD: '2.00' })
    const handoff = source('handoff', 'A-1', { K: '3.25' })
    expect(fa450HandoffCheck([summary, handoff], 50)).toMatchObject({
      actual: { text: '0' }, erp: { text: '2.00' }, difference: 3.25,
    })
    expect(fa450HandoffCheck([summary, handoff, handoff], 50).difference).toBeUndefined()
  })

  it('exposes the original ambiguous heading without assigning an assumed unit', () => {
    expect(describeFa450Field('handoff', '含量/KL', 'G', 'C').unit).toContain('待确认')
    expect(describeFa450Field('summary', '罐产与批号', 'BC', '实际罐产(kg)').unit).toBe('kg')
  })
})

it('checks only the linked FA fermenter lot, not the receiving vessel or a partial number', () => {
  const row = { id: '1', batch_no: 'FA26322', fermenter: '304A', sourceBatch: '304A-1', tank_yield: 0, discharge_date: '2026-12-09' }
  const summary = source('summary', '304A-1', { O: '304A-1', AG: '302A', BC: '0' })
  expect(fa450Review(row, [summary, source('handoff', 'OUT', { A: '2026/12/9' })])).toMatchObject({ tank: '304A', issue: '', measured: 0 })
  expect(fa450Review(row, [summary, summary]).issue).toContain('重复')
  expect(fa450Review(row, [source('summary','304A-1/303A-2',{ O: '304A-1/303A-2' })]).tank).toBeUndefined()
  expect(fa450Review(row, [source('summary','302A-1',{ O: '302A-1', BC: '8' }), source('handoff','OUT',{ A: '2026/12/8' })]).issue)
    .toBe('罐号不一致、产量不一致、放罐日期不一致')
})
