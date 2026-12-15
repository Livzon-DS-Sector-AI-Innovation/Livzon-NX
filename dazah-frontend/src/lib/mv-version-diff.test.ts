import { describe, expect, it } from 'vitest'
import type { Fa450Snapshot, Fa450SourceRow } from './fa450-source'
import { compareMvVersions } from './mv-version-diff'

function row(n: number, values: Record<string, string>, batch = 'TEST'): Fa450SourceRow {
  return { row: n, section: 'summary', batch, formulas: {}, values }
}
function snap(...rows: Fa450SourceRow[]): Fa450Snapshot {
  return { url: '', app_id: '', auto_sync: false, rows }
}

describe('MV 原表版本对比', () => {
  it('按批号关联移行数据，忽略空白与占位符，保留零值', () => {
    const before = snap(row(5, { A: 'TEST', BF: '旧值', B: '—', C: '0' }))
    const after = snap(row(9, { A: 'TEST', BF: '新值', B: '0', D: '   ' }))
    const diff = compareMvVersions(before, after)
    expect(diff.changes).toHaveLength(3)
    expect(diff.changes).toContainEqual(expect.objectContaining({ type: '修改', field: expect.stringContaining('备注'), oldRow: 5, newRow: 9 }))
    expect(diff.changes).toContainEqual(expect.objectContaining({ type: '新增', column: 'B', after: '0' }))
    expect(diff.changes).toContainEqual(expect.objectContaining({ type: '清空', column: 'C', before: '0' }))
  })

  it('同一行改批号时分开显示，不把另一批的值当成更新', () => {
    const result = compareMvVersions(snap(row(1, { BF: 'x' })), snap(row(1, { BF: 'x' }, 'NEXT')))
    expect(result.changes.map(item => item.type)).toEqual(['清空', '新增'])
  })

  it('重复批号的相同行抵消，不确定的匹配标记为待核对', () => {
    const before = snap(row(1, { BF: 'x' }), row(2, { BF: 'y' }))
    expect(compareMvVersions(before, snap(row(3, { BF: 'y' }), row(4, { BF: 'x' }))).changes).toEqual([])
    const result = compareMvVersions(before, snap(row(2, { BF: 'x' }), row(3, { BF: 'z' })))
    expect(result.ambiguous).toBe(1)
    expect(result.changes.map(item => item.type)).toEqual(['清空', '新增'])
  })

  it('报告表头变化且不误报字段顺序变化', () => {
    const sheet = { section: 'summary' as const, title: '示例', url: '', headers: [{ A: '批号', BF: '备注' }] }
    const before = { ...snap(), sheets: [sheet] }
    expect(compareMvVersions(before, { ...snap(), sheets: [{ ...sheet, headers: [{ BF: '备注', A: '批号' }] }] }).headers).toEqual([])
    expect(compareMvVersions(before, { ...snap(), sheets: [{ ...sheet, headers: [{ A: '批号' }] }] }).headers).toEqual(['示例'])
  })
})

it('uses actual FA headers instead of MV template labels', () => {
  const sheet = { section: 'summary' as const, title: 'FA发酵数据汇总', url: '', headers: [{ O: '发酵罐批', BC: '实际罐产(kg)' }] }
  const diff = compareMvVersions({ ...snap(row(4,{ BC: '0' })), sheets: [sheet] },
    { ...snap(row(4,{ BC: '14' })), sheets: [sheet] })
  expect(diff.changes[0]).toMatchObject({ sheet: 'FA发酵数据汇总', field: '实际罐产(kg)', before: '0', after: '14' })
})
