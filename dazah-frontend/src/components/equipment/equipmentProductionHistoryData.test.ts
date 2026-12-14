import { describe, expect, it } from 'vitest'
import type { Fa450Snapshot } from '@/lib/fa450-source'
import type { MvFermentationBatch } from '@/lib/mv-fermentation-detail'
import { equipmentHistoryEntries, filterHistoryEntries } from './equipmentProductionHistoryData'

const batchNo = 'MV-26089'
const member = {
  batch_no: batchNo, fermenter: '304B', planned_inoculation_date: '2026-10-21',
  planned_transfer_date: '2026-10-27', transfer_tank: '301A',
  planned_discharge_date: '2026-11-01', discharge_tank: '301A',
}
const batch: MvFermentationBatch = {
  batch_no: batchNo, members: [{ ...member, actual: null }], actual: null,
  plan_history: [
    { ...member, archive_id: 'new', archived_at: '2026-10-20T05:00:00+08:00', archive_name: '更换发酵罐.xls' },
    { ...member, fermenter: '301B', planned_inoculation_date: '2026-10-10', planned_transfer_date: '2026-10-16',
      planned_discharge_date: '2026-10-22', archive_id: 'old', archived_at: '2026-10-09T05:00:00+08:00', archive_name: '原排产.xls' },
  ],
}
const snapshot: Fa450Snapshot = {
  app_id: '', url: '', auto_sync: false,
  rows: [{ batch: batchNo, section: 'summary', row: 5, formulas: {}, values: { U: '301B', V: '2026/10/21', AQ: '2026-11-01' } }],
}

describe('equipment production history', () => {
  it('keeps a single batch entry and filters historical plan and actual by their own dates', () => {
    const entries = equipmentHistoryEntries('MV', '301B', [batch], snapshot)
    expect(filterHistoryEntries(entries, 'all', null)).toMatchObject([{ batchNo, planned: true, actual: true }])
    expect(filterHistoryEntries(entries, 'all', ['2026-10-12', '2026-10-12']))
      .toMatchObject([{ planned: true, actual: false, date: { start: '2026-10-10', end: '2026-10-16' } }])
    expect(filterHistoryEntries(entries, 'all', ['2026-10-25', '2026-10-25']))
      .toMatchObject([{ planned: false, actual: true, date: { start: '2026-10-21', end: '2026-11-01' } }])
    expect(filterHistoryEntries(entries, 'plan', ['2026-10-25', '2026-10-25'])).toEqual([])
  })

  it('matches a transfer tank in the transfer phase without treating it as the initial fermenter', () => {
    const entries = equipmentHistoryEntries('MV', '301A', [batch], snapshot)
    expect(filterHistoryEntries(entries, 'all', ['2026-10-09', '2026-10-09'])).toEqual([])
    expect(filterHistoryEntries(entries, 'plan', ['2026-10-28', '2026-10-28']))
      .toMatchObject([{ planned: true, actual: false, date: { start: '2026-10-27', end: '2026-11-01' } }])
    expect(equipmentHistoryEntries('MV', '301', [batch], snapshot)).toEqual([])
  })

  it('uses the LV fermenter and dates without mistaking the neighboring MV-style fields for actual use', () => {
    const number = 'LV-99701'
    const lv: MvFermentationBatch = { ...batch, batch_no: number, plan_history: null,
      members: [{ ...member, batch_no: number, actual: null }] }
    const lvSnapshot: Fa450Snapshot = { ...snapshot, rows: [{
      batch: number, section: 'summary', row: 5, formulas: {},
      values: { U: '305B', V: '301B', W: '2026-08-05', AR: '2026-08-16' },
    }] }
    expect(filterHistoryEntries(equipmentHistoryEntries('LV', '301B', [lv], lvSnapshot), 'actual', null))
      .toMatchObject([{ batchNo: number, actual: true, needsReview: true, date: { start: '2026-08-05', end: '2026-08-16' } }])
    expect(equipmentHistoryEntries('LV', '305B', [lv], lvSnapshot)).toEqual([])
    const only = lvSnapshot.rows?.[0]
    expect(only).toBeDefined()
    if (only) expect(equipmentHistoryEntries('LV', '301B', [lv], { ...lvSnapshot, rows: [only, { ...only, row: 6 }] })).toEqual([])
  })
})
