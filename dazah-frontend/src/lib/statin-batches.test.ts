import { describe, expect, it } from 'vitest'
import { findStatinBatch, statinBatchHref, statinTankUsage } from './statin-batches'
import type { MvFermentationBatch } from './mv-fermentation-detail'

const batch: MvFermentationBatch = {
  batch_no: 'MV-26001/002',
  actual: null,
  members: [{
    batch_no: 'MV-26002', fermenter: '304B', transfer_tank: '304B / 305B',
    discharge_tank: '305B', planned_inoculation_date: null, planned_transfer_date: null,
    planned_discharge_date: null, actual: null,
  }],
}

describe('statin links and equipment matching', () => {
  it('opens an exact batch or a uniquely assigned child and encodes compound IDs', () => {
    expect(findStatinBatch([batch], ' mv-26002 ')).toBe(batch)
    expect(findStatinBatch([batch, { ...batch, batch_no: 'MV-26002/003' }], 'MV-26002')).toBeUndefined()
    expect(statinBatchHref('MV', batch.batch_no)).toBe('/production/batches/data/mevastatin?batch=MV-26001%2F002')
  })

  it('uses only the fermenter from the summary as actual and keeps plan unchanged', () => {
    expect(statinTankUsage(batch, [
      { batch: 'MV-26002', section: 'summary', row: 5, formulas: {}, values: { U: ' 301b ', I: '201B' } },
      { batch: 'MV-26002', section: 'air', row: 7, formulas: {}, values: { U: '303B' } },
    ])).toEqual({ planned: ['304B', '305B'], actual: ['301B'], needsReview: true })
    expect(statinTankUsage(batch).actual).toEqual([])
  })
})
