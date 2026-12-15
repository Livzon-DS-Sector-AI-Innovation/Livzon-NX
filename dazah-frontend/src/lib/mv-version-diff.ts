import type { Fa450Snapshot, Fa450SourceRow } from './fa450-source'
import { MV_FERMENTATION_TEMPLATE } from './mv-fermentation-template'

const fields = new Map<string, string>()
for (const sheet of MV_FERMENTATION_TEMPLATE) {
  for (const group of sheet.groups) {
    for (const [column, field] of Object.entries(group.fields)) {
      fields.set(sheet.key + column, group.title + ' · ' + field)
    }
  }
}

export type MvChange = {
  type: '新增' | '修改' | '清空'
  batch: string
  sheet: string
  field: string
  column: string
  before: string
  after: string
  oldRow?: number
  newRow?: number
}

function meaningful(value: string | undefined) {
  const text = value?.trim() || ''
  return text === '—' ? '' : text
}

function fingerprint(row: Fa450SourceRow) {
  return JSON.stringify(Object.keys(row.values).sort().flatMap(key => {
    const value = meaningful(row.values[key])
    return value ? [[key, value]] : []
  }))
}

export function compareMvVersions(before: Fa450Snapshot, after: Fa450Snapshot) {
  const changes: MvChange[] = []
  const groups = new Map<string, { old: Fa450SourceRow[]; current: Fa450SourceRow[] }>()
  const headers: string[] = []
  let ambiguous = 0
  for (const sheet of after.sheets || []) {
    const prior = before.sheets?.find(x => x.section === sheet.section)
    const canonical = (rows: typeof sheet.headers) => JSON.stringify(rows?.map(row => Object.entries(row).sort(([a], [b]) => a.localeCompare(b))))
    if (!prior || canonical(prior.headers) !== canonical(sheet.headers)) headers.push(sheet.title)
  }
  for (const sheet of before.sheets || []) {
    if (!after.sheets?.some(next => next.section === sheet.section)) headers.push(sheet.title)
  }
  for (const [side, data] of [['old', before], ['current', after]] as const) {
    for (const row of data.rows || []) {
      const key = JSON.stringify([row.section, row.batch])
      const group = groups.get(key) || { old: [], current: [] }
      group[side].push(row)
      groups.set(key, group)
    }
  }
  function compare(old?: Fa450SourceRow, current?: Fa450SourceRow) {
    const row = current || old
    if (!row) return
    const meta = (after.sheets ?? []).find(s => s.section === row.section) ?? before.sheets?.find(s => s.section === row.section)
    const sheet = meta?.title || MV_FERMENTATION_TEMPLATE.find(s => s.key === row.section)?.name || row.section
    for (const column of new Set([...Object.keys(old?.values || {}), ...Object.keys(current?.values || {})])) {
      const prior = meaningful(old?.values[column])
      const next = meaningful(current?.values[column])
      if (prior === next) continue
      const label = meta?.headers?.map(header => header[column]).filter(Boolean).join(' · ')
      changes.push({
        type: !prior ? '新增' : !next ? '清空' : '修改',
        batch: row.batch, sheet, column, field: label || (!meta && fields.get(row.section + column)) || column,
        before: prior, after: next, oldRow: old?.row, newRow: current?.row,
      })
    }
  }
  for (const { old, current } of groups.values()) {
    if (old.length <= 1 && current.length <= 1) {
      compare(old[0], current[0])
      continue
    }
    // Cancel identical rows first. Never infer an edit from a changed row number.
    const unmatched = new Map<string, Fa450SourceRow[]>()
    for (const row of old) {
      const key = fingerprint(row)
      const candidates = unmatched.get(key) || []
      candidates.push(row)
      unmatched.set(key, candidates)
    }
    const added = current.filter(row => !unmatched.get(fingerprint(row))?.pop())
    const removed = [...unmatched.values()].flat()
    if (added.length && removed.length) ambiguous++
    for (const row of removed) compare(row)
    for (const row of added) compare(undefined, row)
  }
  return { changes, headers, ambiguous }
}
