import { describe, expect, it } from 'vitest'
import { filterMvBatches, hasMvMeasurement, mvDischargeDate, type MvFermentationBatch, type MvFermentationMember } from './mv-fermentation-detail'
import { MV_FERMENTATION_TEMPLATE } from './mv-fermentation-template'

const member: MvFermentationMember = {
  batch_no: 'MV-26002',
  fermenter: '305B',
  planned_inoculation_date: '2026-11-29',
  planned_transfer_date: null,
  transfer_tank: null,
  planned_discharge_date: '2026-12-11',
  discharge_tank: '301A',
  actual: null,
}

const planned: MvFermentationBatch = { batch_no: member.batch_no, members: [member], actual: null }
const measured: MvFermentationBatch = {
  batch_no: 'MV-26001/002',
  members: [{ ...member, batch_no: 'MV-26001' }, member],
  actual: { dump_date: null, dumped_at: '2026-12-12T10:00:00', inoculated_at: null, yield_kg: 0, remark: null },
}

describe('MV single-batch details', () => {
  it('preserves each of the 11 worksheet layouts and all 255 field positions', () => {
    expect(MV_FERMENTATION_TEMPLATE.map(sheet => sheet.groups.flatMap(group => Object.keys(group.fields)).length))
      .toEqual([58, 29, 23, 20, 20, 20, 20, 20, 12, 20, 13])
    expect(MV_FERMENTATION_TEMPLATE.find(sheet => sheet.key === 'materials')?.groups[0].fields)
      .toMatchObject({ A: '批号', B: '罐号', D: expect.stringContaining('批号'), F: expect.stringContaining('批号') })
  })

  it('searches a compound batch by its full child number and preserves zero as a measurement', () => {
    expect(filterMvBatches([planned, measured], 'actual', 'mv-26002')).toEqual([measured])
    expect(filterMvBatches([planned, measured], 'planned', 'mv-26002')).toEqual([planned])
    expect(hasMvMeasurement(measured)).toBe(true)
    expect(mvDischargeDate(measured)).toBe('2026-12-12')
    expect(mvDischargeDate(planned)).toBeUndefined()
  })
})
