import { describe, expect, it } from 'vitest'
import type { Fa450Snapshot, Fa450SourceRow } from './fa450-source'
import { batchProcessReadings } from './batch-process-comparison'

const snapshot: Fa450Snapshot = {
  version: 'test', url: 'https://example.test/sheets/example',
  app_id: '', auto_sync: false,
  sheets: [{ section: 'ph', title: 'pH', url: 'https://example.test/sheets/example?sheet=a',
    headers: [{ A: '批号' }, { B: '接后', C: '6h', G: '接后', H: '2h', I: '6.5h', J: '出罐' }] }],
  rows: [],
}

const sample = {
  batch: 'LV-12345', row: 2, section: 'ph',
  formulas: {},
  values: { B: '7.1', C: '7.0', G: '7.2', H: '—', I: '6.5', J: '6.4' },
} satisfies Fa450SourceRow

describe('batch process comparison', () => {
  it('does not plot a child measurement as the combined batch', () => {
    const parent = 'LV-12345/346'
    const childOnly = batchProcessReadings(snapshot, [sample], 'ph', '发酵罐', parent)
    expect(childOnly.points).toEqual([])
    const exact = batchProcessReadings(snapshot, [sample, { ...sample, batch: parent, row: 9 }], 'ph', '发酵罐', parent)
    expect(exact.points[0]?.value).toBe(7.2)
    expect(exact.issue).toBe('')
  })

  it('compares elapsed hours in the chosen stage and preserves an empty measuring slot', () => {
    const result = batchProcessReadings(snapshot, [sample], 'ph', '发酵罐', sample.batch)
    expect(result.points.map(p => [p.hour, p.value])).toEqual([[0, 7.2], [2, null], [6.5, 6.5]])
    expect(result.source).toContain('sheet=a')
    expect(batchProcessReadings(snapshot, [sample], 'ph', '种子罐', sample.batch).points.map(p => p.hour)).toEqual([0, 6])
  })

  it('requires review when one batch maps to two source rows', () => {
    expect(batchProcessReadings(snapshot, [sample, { ...sample, row: 3 }], 'ph', '发酵罐', sample.batch).issue)
      .toBe('有多条原表记录，请先核对')
    expect(batchProcessReadings(snapshot, [], 'ph', '发酵罐', sample.batch).points).toEqual([])
  })

  it('keeps mixed percentage and plain readings out of the same curve', () => {
    const mixed = { ...sample, values: { ...sample.values, G: '72%', I: '0.65' } }
    const readings = batchProcessReadings(snapshot, [mixed], 'ph', '发酵罐', sample.batch)
    expect(readings.points).toEqual([])
    expect(readings.issue).toContain('核对单位')
    const percent = { ...mixed, values: { ...mixed.values, I: '65％' } }
    const valid = batchProcessReadings(snapshot, [percent], 'ph', '发酵罐', sample.batch)
    expect(valid.unit).toBe('%')
    expect(valid.points.map(point => point.value)).toEqual([72, null, 65])
  })
})
