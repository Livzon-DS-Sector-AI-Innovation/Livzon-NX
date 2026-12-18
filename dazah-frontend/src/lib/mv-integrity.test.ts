import dayjs from 'dayjs'
import { describe, expect, it } from 'vitest'
import type { Fa450Snapshot, Fa450SourceRow } from './fa450-source'
import type { MvFermentationBatch, MvFermentationMember } from './mv-fermentation-detail'
import { makeMvReview } from './mv-integrity'

const now = dayjs('2026-12-14')
const actual = { dump_date: '2026-12-12', dumped_at: null, inoculated_at: null, yield_kg: null, remark: null }
const member = (batch_no: string): MvFermentationMember => ({
  batch_no, actual, discharge_tank: null, fermenter: null,
  planned_discharge_date: null, planned_inoculation_date: null, planned_transfer_date: null, transfer_tank: null,
})
const batch = (name: string, members: MvFermentationMember[] = []): MvFermentationBatch => ({
  batch_no: name, actual, members,
})
const row = (name: string, at: number, values: Record<string, string> = {}): Fa450SourceRow => ({
  batch: name, row: at, section: 'summary', values, formulas: {},
})
const snapshot = (rows: Fa450SourceRow[]): Fa450Snapshot => ({
  url: '', app_id: '', version: 'active', auto_sync: false, rows,
})

describe('MV 数据核对', () => {
  it('合并批关联子批，按实际放罐和延后天数检查缺项，0有效', () => {
    const plan = [batch('MV-12345/46', [member('MV-12345'), member('MV-12346')])]
    const data = snapshot([row('MV-12345', 5, { B: '0', BF: '—' }), row('MV-12346', 6, { B: '正常', BF: '正常' })])
    data.integrity_rules = {
      delay_days: 3, sheets: {
        summary: { required: true, columns: ['B', 'BF'], max_rows: 0 },
        air: { required: true, max_rows: 0 },
      },
    }
    expect(makeMvReview(plan, data, now).batches.get(plan[0].batch_no)?.status).toBe('waiting')
    const result = makeMvReview(plan, data, now.add(1, 'day')).batches.get(plan[0].batch_no)!
    expect(result.status).toBe('missing')
    expect(result.coverage).toBe(1)
    expect(result.issues.map(issue => issue.type)).toEqual(['缺字段', '缺工作表'])
    expect(result.issues[0].text).toContain('备注')
    expect(result.issues[0].text).not.toContain('菌号')
  })

  it('保留冲突和未匹配批号，人工关联只归到选中的系统批次', () => {
    const plan = [batch('A1', [member('SUB')]), batch('A2', [member('SUB')])]
    const data = snapshot([row('SUB', 5), row('OTHER', 6)])
    expect(makeMvReview(plan, data, now).unmatched.size).toBe(2)
    data.links = { SUB: 'A1', OTHER: 'A2' }
    const result = makeMvReview(plan, data, now)
    expect(result.unmatched.size).toBe(0)
    expect(result.batches.get('A1')?.rows.map(r => r.batch)).toEqual(['SUB'])
    expect(result.batches.get('A2')?.rows.map(r => r.batch)).toEqual(['OTHER'])
  })

  it('默认只提示多行待核对，可按工作表允许多行', () => {
    const plan = [batch('A1')]
    const data = snapshot([row('A1', 5), row('A1', 6)])
    expect(makeMvReview(plan, data, now).batches.get('A1')?.status).toBe('review')
    data.integrity_rules = { delay_days: 0, sheets: { summary: { required: false, max_rows: null } } }
    expect(makeMvReview(plan, data, now).batches.get('A1')?.status).toBe('linked')
  })
})
