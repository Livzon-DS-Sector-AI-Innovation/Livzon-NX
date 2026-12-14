import dayjs from 'dayjs'
import type { components } from '@/types/generated/schema'
import { normalizeFa450Batch, type Fa450Snapshot, type Fa450SourceRow } from './fa450-source'
import { mvDischargeDate, type MvFermentationBatch } from './mv-fermentation-detail'
import { MV_FERMENTATION_TEMPLATE } from './mv-fermentation-template'

export type MvRules = components['schemas']['MvIntegrityRules']
export type MvRule = components['schemas']['MvSheetRule']
export type ReviewStatus = 'linked' | 'waiting' | 'missing' | 'review' | 'empty' | 'unavailable'
export const reviewLabels: Record<ReviewStatus, string> = {
  linked: '已关联', waiting: '未到核对时间', missing: '待补充', review: '待核对', empty: '暂无数据', unavailable: '尚未同步',
}
export const sheetNames = new Map<string, string>(MV_FERMENTATION_TEMPLATE.map(s => [s.key, s.name]))
export const sheetFields = new Map(MV_FERMENTATION_TEMPLATE.map(s => [s.key,
  s.groups.flatMap(group => Object.entries(group.fields).map(([column, title]) => ({
    value: column, label: column + ' · ' + group.title + ' · ' + title,
  }))),
]))
export const batchKey = normalizeFa450Batch

export function sourceRowUrl(snapshot: Fa450Snapshot, row: Fa450SourceRow) {
  const origin = snapshot.sheets?.find(sheet => sheet.section === row.section)
  if (!origin) return snapshot.url || undefined
  if (origin.url.includes('/base/')) return origin.url
  return origin.url + '&range=A' + row.row
}

type ReviewIssue = {
  type: '缺工作表' | '缺字段' | '多条记录' | '批号冲突'
  section: Fa450SourceRow['section']
  text: string
  rows: Fa450SourceRow[]
}

export type BatchReview = {
  status: ReviewStatus
  due: boolean
  rows: Fa450SourceRow[]
  coverage: number
  updatedAt?: string
  sourceBatches: string[]
  issues: ReviewIssue[]
}

const filled = (value?: string) => !!value?.trim() && value.trim() !== '—'
export function makeMvReview(batchList: MvFermentationBatch[], snapshot: Fa450Snapshot | null, now = dayjs()) {
  const routes = new Map<string, Set<string>>()
  for (const batch of batchList) {
    const aliases = [batch.batch_no, ...batch.members.map(m => m.batch_no)]
    for (const alias of aliases.map(batchKey)) {
      const candidates = routes.get(alias) ?? new Set<string>()
      candidates.add(batch.batch_no)
      routes.set(alias, candidates)
    }
  }
  const groupRows = new Map<string, Fa450SourceRow[]>()
  const conflicts = new Map<string, Fa450SourceRow[]>()
  const unmatched = new Map<string, Fa450SourceRow[]>()
  const manualLinks = snapshot?.links ?? {}
  const groupNames = new Map(batchList.map(b => [batchKey(b.batch_no), b.batch_no]))
  for (const row of snapshot?.rows ?? []) {
    const key = batchKey(row.batch)
    const candidates = routes.get(key)
    const manual = groupNames.get(manualLinks[key] ?? '')
    const ambiguous = !!candidates && candidates.size > 1 && !(manual && candidates.has(manual))
    const target = candidates?.size === 1 ? [...candidates][0] : manual
    if (candidates && ambiguous) {
      for (const batch of candidates) conflicts.set(batch, [...(conflicts.get(batch) ?? []), row])
    }
    if (!target || ambiguous) {
      unmatched.set(key, [...(unmatched.get(key) ?? []), row])
    } else {
      const grouped = groupRows.get(target) ?? []
      grouped.push(row)
      groupRows.set(target, grouped)
    }
  }

  const rules = snapshot?.integrity_rules
  const checks = Object.entries(rules?.sheets ?? {})
  const hasRequired = checks.some(([, rule]) => rule.required || rule.columns?.length)
  const output = new Map<string, BatchReview>()
  for (const batch of batchList) {
    const actualDate = mvDischargeDate(batch)
    const memberDates = batch.members.map(m => m.actual?.dump_date ?? m.actual?.dumped_at?.slice(0, 10))
    const discharge = actualDate ?? (memberDates.length && memberDates.every(Boolean)
      ? memberDates.filter((value): value is string => !!value).sort().at(-1) : undefined)
    const due = !!discharge && !now.isBefore(dayjs(discharge).add(rules?.delay_days ?? 0, 'day'), 'day')
    const rows = [...(groupRows.get(batch.batch_no) ?? [])].sort((a, b) =>
      Number(batchKey(b.batch) === batchKey(batch.batch_no)) - Number(batchKey(a.batch) === batchKey(batch.batch_no)) || a.row - b.row)
    const sourceBatches = [...new Set([
      batchKey(batch.batch_no),
      ...batch.members.map(member => batchKey(member.batch_no)),
      ...rows.map(row => batchKey(row.batch)),
      ...Object.keys(manualLinks).filter(key => manualLinks[key] === batchKey(batch.batch_no)),
    ])]
    const updatedAt = rows.map(row => snapshot?.batch_updated_at?.[batchKey(row.batch)])
      .filter((value): value is string => !!value).sort().at(-1)
    const issues: ReviewIssue[] = (conflicts.get(batch.batch_no) ?? []).map(row => ({
      type: '批号冲突', section: row.section, text: row.batch + ' 可匹配多个系统批次', rows: [row],
    }))
    const sections = new Map<string, Fa450SourceRow[]>()
    for (const row of rows) sections.set(row.section, [...(sections.get(row.section) ?? []), row])
    for (const [section, sheetRows] of sections) {
      const limit = checks.find(([key]) => key === section)?.[1].max_rows
      if (limit === null) continue
      const byBatch = new Map<string, Fa450SourceRow[]>()
      for (const row of sheetRows) {
        const key = batchKey(row.batch)
        byBatch.set(key, [...(byBatch.get(key) ?? []), row])
      }
      for (const [key, entries] of byBatch) {
        if (entries.length > (limit || 1)) issues.push({
          type: '多条记录', section: entries[0].section, rows: entries,
          text: key + ' 有 ' + entries.length + ' 条' + (limit ? '，规则上限 ' + limit + ' 条' : '，请确认是否为合法多行'),
        })
      }
    }
    if (due) for (const template of MV_FERMENTATION_TEMPLATE) {
      const rule = rules?.sheets?.[template.key]
      if (!rule) continue
      const sheetRows = sections.get(template.key) ?? []
      if (!sheetRows.length && (rule.required || rule.columns?.length)) {
        issues.push({ type: '缺工作表', section: template.key, text: '没有本批次记录', rows: [] })
      }
      for (const row of sheetRows) {
        const blank = (rule.columns ?? []).filter(column => !filled(row.values[column]))
        if (!blank.length) continue
        const labels = blank.map(col => sheetFields.get(template.key)?.find(f => f.value === col)?.label ?? col)
        issues.push({ type: '缺字段', section: template.key, text: labels.join('、'), rows: [row] })
      }
    }
    const status: ReviewStatus = !snapshot?.version ? 'unavailable'
      : issues.some(i => i.type === '多条记录' || i.type === '批号冲突') ? 'review'
      : issues.length ? 'missing'
      : hasRequired && !due ? 'waiting'
      : rows.length ? 'linked' : 'empty'
    output.set(batch.batch_no, { status, due, rows, coverage: sections.size, issues, updatedAt, sourceBatches })
  }
  return { batches: output, unmatched }
}
