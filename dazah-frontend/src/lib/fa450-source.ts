import type { components } from '@/types/generated/schema'
import type { Fa450Batch } from '@/lib/fa-450-details'
import type { Fa450Sheet } from '@/lib/fa-450-template'

export type Fa450Snapshot = components['schemas']['Fa450WorkbookSnapshot']
export type Fa450SourceRow = components['schemas']['Fa450SourceRow']

export function normalizeFa450Batch(batch: string) {
  return batch.normalize('NFKC').trim().toUpperCase()
}

export function indexFa450Rows(rows: Fa450SourceRow[] = []) {
  const summaryBatches = new Set<string>()
  const dischargeMap = new Map<string, string | null>()
  for (const row of rows) {
    if (row.section !== 'summary') continue
    summaryBatches.add(row.batch)
    const discharge = normalizeFa450Batch(row.values.BE ?? '')
    if (discharge) {
      const prior = dischargeMap.get(discharge)
      dischargeMap.set(discharge, prior === undefined || prior === row.batch ? row.batch : null)
    }
  }

  const index = new Map<string, Fa450SourceRow[]>()
  for (const row of rows) {
    const key = row.section === 'handoff' && !summaryBatches.has(row.batch)
      ? dischargeMap.get(row.batch) ?? row.batch
      : row.batch
    const matches = index.get(key) ?? []
    matches.push(row)
    index.set(key, matches)
  }
  return index
}

export function withFa450SourceBatches(
  batches: Fa450Batch[],
  sourceIndex: Map<string, Fa450SourceRow[]>,
  links: Record<string, string>,
) {
  const counts = new Map<string, number>()
  for (const row of batches) {
    const key = normalizeFa450Batch(row.batch_no)
    counts.set(key, (counts.get(key) ?? 0) + 1)
  }
  const reserved = new Set(Object.values(links))
  const attached = new Set<string>()
  const combined = batches.map(row => {
    const key = normalizeFa450Batch(row.batch_no)
    const sourceBatch = links[key] ?? (reserved.has(key) ? undefined : key)
    if (counts.get(key) !== 1 || !sourceBatch || !sourceIndex.has(sourceBatch)) return row
    attached.add(sourceBatch)
    return { ...row, sourceBatch }
  })
  for (const [sourceBatch, rows] of sourceIndex) {
    if (attached.has(sourceBatch)) continue
    const summaries = rows.filter(row => row.section === 'summary')
    const handoffs = rows.filter(row => row.section === 'handoff')
    combined.push({
      id: `feishu-${sourceBatch}`,
      batch_no: sourceBatch,
      fermenter: null,
      sourceBatch,
      entry_date: summaries.length === 1 ? summaries[0].values.N : undefined,
      discharge_date: handoffs.length === 1 ? handoffs[0].values.A : undefined,
    })
  }
  return combined
}

type WeighedValue = { text: string | number | null | undefined; ambiguous: boolean }

function quantity(rows: Fa450SourceRow[], section: Fa450Sheet, column: string): WeighedValue {
  const matching = rows.filter(row => row.section === section)
  return {
    text: matching.length === 1 ? matching[0].values[column] : undefined,
    ambiguous: matching.length > 1,
  }
}

export function comparableKg(raw: WeighedValue['text']): number | undefined {
  const text = String(raw ?? '').trim()
  if (!/^(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?$/.test(text)) return undefined
  const amount = Number(text.replaceAll(',', ''))
  return Number.isFinite(amount) ? amount : undefined
}

export function fa450HandoffCheck(rows: Fa450SourceRow[], systemYield?: number | null) {
  const observed = quantity(rows, 'summary', 'BC')
  const erp = quantity(rows, 'summary', 'BD')
  const handoff = quantity(rows, 'handoff', 'K')
  const actual = !observed.ambiguous && observed.text == null ? { text: systemYield, ambiguous: false } : observed
  // The template gives the measured and handoff totals in kg. The ERP
  // column's unit is unspecified, so include its raw value without comparison.
  const a = comparableKg(actual.text)
  const h = comparableKg(handoff.text)
  const difference = a != null && h != null
    ? Number((h - a).toFixed(Math.max(decimalPlaces(actual.text), decimalPlaces(handoff.text))))
    : undefined
  return {
    actual, erp, handoff, difference, usesSystemYield: !observed.ambiguous && observed.text == null,
  }
}

function decimalPlaces(value: WeighedValue['text']) {
  return Math.min(12, String(value).split('.')[1]?.length ?? 0)
}

export function fa450BatchHref(batch: string) {
  return '/production/batches/workshop/103/phenylalanine?' + new URLSearchParams({ batch })
}

export function fa450Review(batch: Fa450Batch, rows: Fa450SourceRow[]) {
  const summaries = rows.filter(r => r.section === 'summary')
  const summary = summaries.length === 1 ? summaries[0] : undefined
  const lot = normalizeFa450Batch(summary?.values.O ?? '')
  const tank = lot && lot === summary?.batch ? /^(30[234]A)-[0-9]+$/.exec(lot)?.[1] : undefined
  const planned = batch.actual?.discharge_tank
  const quantity = summary?.values.BC?.trim()
  const measured = comparableKg(quantity)
  const reasons: string[] = []
  if (summaries.length > 1) reasons.push('飞书罐批重复')
  else if (batch.sourceBatch && !summary) reasons.push('缺少发酵汇总')
  else if (summary && !tank) reasons.push('飞书发酵罐号待核对')
  if (new Set([planned, tank, batch.fermenter].filter(Boolean)).size > 1) reasons.push('罐号不一致')
  if (quantity && measured == null) reasons.push('产量格式异常')
  else if (measured != null && batch.tank_yield != null && measured !== batch.tank_yield) reasons.push('产量不一致')
  const handoffs = rows.filter(r => r.section === 'handoff')
  const handoff = handoffs.length === 1 ? handoffs[0].values.A?.trim() : undefined
  const day = fa450Date(handoff)
  if (handoffs.length > 1) reasons.push('交接罐批重复')
  else if (handoff && !day) reasons.push('放罐日期格式异常')
  else if (day && batch.discharge_date && day !== batch.discharge_date) reasons.push('放罐日期不一致')
  return { tank, measured, day, start: fa450Date(summary?.values.N), issue: reasons.join('、') }
}

function fa450Date(raw?: string) {
  const parts = raw?.trim().match(/^(20\d\d)[年/.-](\d{1,2})[月/.-](\d{1,2})(?:日|[ T]|$)/)
  if (!parts) return undefined
  const date = [parts[1], parts[2].padStart(2, '0'), parts[3].padStart(2, '0')].join('-')
  const value = new Date(date)
  return Number.isFinite(value.getTime()) && value.toISOString().slice(0, 10) === date ? date : undefined
}
