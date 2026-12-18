import type { Fa450Snapshot, Fa450SourceRow } from './fa450-source'

type LvSheet = { key: Fa450SourceRow['section']; name: string }
type SheetMeta = NonNullable<Fa450Snapshot['sheets']>[number]

export const lvSupportingSheets: LvSheet[] = [
  { key: 'materials', name: '基础料统计' },
  { key: 'sterilization', name: '灭菌降温统计' },
]

export const lvProcessSheets: LvSheet[] = [
  { key: 'air', name: '空气流量' },
  { key: 'speed', name: '转速' },
  { key: 'oxygen', name: '溶氧' },
  { key: 'ph', name: 'pH' },
  { key: 'sugar', name: '总糖' },
  { key: 'reducingSugar', name: '还原糖' },
  { key: 'biomass', name: '菌浓' },
  { key: 'soybeanOil', name: '补豆油' },
  { key: 'sugarFeed', name: '补糖量' },
]

function columnIndex(column: string) {
  return [...column].reduce((index, letter) => index * 26 + letter.charCodeAt(0) - 64, 0)
}

// Build display names from the selected snapshot. Each sheet keeps its own
// units, merged header groups and actual sampling times when viewing old data.
export function lvSheetTemplate(sheet: LvSheet, meta: SheetMeta) {
  const headers = meta.headers ?? []
  const columns = [...new Set(headers.flatMap(row => Object.keys(row)))]
    .sort((a, b) => columnIndex(a) - columnIndex(b))
  const basics = { title: '批次', fields: { A: '批号' } }

  function group(title: string, start: string, end: string, fillMaterial = false) {
    let parent = ''
    const fields: Record<string, string> = {}
    for (const column of columns) {
      const index = columnIndex(column)
      if (index < columnIndex(start) || index > columnIndex(end)) continue
      const first = headers[0]?.[column]?.trim()
      const second = headers[1]?.[column]?.trim()
      const third = headers[2]?.[column]?.trim()
      if (fillMaterial && second) parent = second
      const labels = fillMaterial ? [second || (third ? parent : first), third]
        : [second || first, third]
      fields[column] = [...new Set(labels.filter(Boolean))].join(' · ') || column
    }
    return { title, fields }
  }

  const end = columns.at(-1) ?? 'A'
  let groups
  if (sheet.key === 'materials') {
    groups = [basics, group('种子罐基础料', 'B', 'J', true), group('发酵罐基础料', 'K', 'U', true),
      group('发酵罐泡敌用量', 'V', 'Z'), group('种子罐泡敌用量', 'AA', 'AD')]
  } else if (sheet.key === 'sterilization') {
    groups = [basics, group('种子灭菌降温统计', 'B', 'L'), group('发酵灭菌降温统计', 'M', 'W')]
  } else if (sheet.key === 'soybeanOil' || sheet.key === 'sugarFeed') {
    const readings = group(sheet.name, 'B', end)
    readings.fields = { A: '批号', ...readings.fields }
    if (sheet.key === 'sugarFeed' && headers[1]?.C === '开始补糖' && headers[2]?.D === '补糖量L') {
      readings.fields.D = '开始补糖 · 补糖量L'
    }
    groups = [readings]
  } else {
    groups = [basics, group('种子罐', 'B', 'F'), group('发酵罐', 'G', end)]
  }
  return { ...sheet, groups: groups.filter(group => Object.keys(group.fields).length) }
}
