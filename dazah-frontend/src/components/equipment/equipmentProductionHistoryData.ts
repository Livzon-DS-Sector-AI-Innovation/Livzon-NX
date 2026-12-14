import type { Fa450Snapshot } from '@/lib/fa450-source'
import { normalizeFa450Batch } from '@/lib/fa450-source'
import { indexLvWorkbookActuals, lvTankNeedsReview } from '@/lib/lv-workbook'
import type { MvFermentationBatch } from '@/lib/mv-fermentation-detail'
import { makeMvReview } from '@/lib/mv-integrity'
import { statinTanks, statinTankUsage, statinWorkbookDate, type StatinProduct } from '@/lib/statin-batches'

type DateSpan = { start?: string; end?: string }
export type DateRange = [string, string]
export type Usage = 'all' | 'plan' | 'actual'
export type HistoryEntry = {
  index: string
  batchNo: string
  product: StatinProduct
  planned: DateSpan[]
  actual: DateSpan[]
  needsReview: boolean
}

function datedSpan(start: string | null | undefined, end: string | null | undefined): DateSpan {
  const first = start || end || undefined
  return { start: first, end: end && first && end >= first ? end : first }
}

function planSpans(batch: MvFermentationBatch, tank: string) {
  const allocations = batch.plan_history?.length ? batch.plan_history : batch.members
  return allocations.flatMap(row => {
    const spans: DateSpan[] = []
    if (statinTanks([row.fermenter]).includes(tank)) {
      spans.push(datedSpan(row.planned_inoculation_date, row.planned_transfer_date ?? row.planned_discharge_date))
    }
    if (statinTanks([row.transfer_tank]).includes(tank)) {
      spans.push(datedSpan(row.planned_transfer_date, row.planned_discharge_date))
    }
    if (statinTanks([row.discharge_tank]).includes(tank)) {
      spans.push(datedSpan(row.planned_discharge_date, row.planned_discharge_date))
    }
    return spans
  })
}

export function equipmentHistoryEntries(
  product: StatinProduct, tank: string, batches: MvFermentationBatch[], snapshot: Fa450Snapshot | null,
): HistoryEntry[] {
  const review = product === 'MV' && snapshot ? makeMvReview(batches, snapshot) : undefined
  const lvActuals = product === 'LV' ? indexLvWorkbookActuals(batches, snapshot) : undefined
  return batches.flatMap(batch => {
    const source = review?.batches.get(batch.batch_no)?.rows ?? []
    const planned = planSpans(batch, tank)
    const lvMatches = (lvActuals?.get(batch.batch_no) ?? []).filter(row => row.tanks.includes(tank))
    const actual = lvActuals ? lvMatches.map(row => datedSpan(row.entryDate, row.dischargeDate))
      : source.filter(row => row.section === 'summary' && statinTanks([row.values.U]).includes(tank)).map(row => {
      const member = batch.members.find(item => normalizeFa450Batch(item.batch_no) === normalizeFa450Batch(row.batch))
      const recorded = member?.actual ?? batch.actual
      const start = statinWorkbookDate(row.values.V) ?? recorded?.inoculated_at?.slice(0, 10)
      const end = statinWorkbookDate(row.values.AQ) ?? recorded?.dump_date ?? recorded?.dumped_at?.slice(0, 10)
      return datedSpan(start, end)
    })
    if (!planned.length && !actual.length) return []
    return [{
      index: `${product}:${batch.batch_no}`, batchNo: batch.batch_no, product, planned, actual,
      needsReview: actual.length > 0 && (lvActuals ? lvMatches.some(row => lvTankNeedsReview(batch, row)) : statinTankUsage(batch, source).needsReview),
    }]
  })
}

export function filterHistoryEntries(entries: HistoryEntry[], usage: Usage, range: DateRange | null) {
  const matches = (span: DateSpan) => !range || (span.start && span.end && span.start <= range[1] && span.end >= range[0])
  return entries.flatMap(row => {
    const planned = usage === 'actual' ? [] : row.planned.filter(matches)
    const actual = usage === 'plan' ? [] : row.actual.filter(matches)
    if (!planned.length && !actual.length) return []
    const relevant = (actual.length ? actual : planned).filter(span => !!span.start)
    const date = relevant.sort((a, b) => (b.start ?? '').localeCompare(a.start ?? ''))[0]
    return [{ ...row, planned: !!planned.length, actual: !!actual.length, date }]
  }).sort((a, b) => (b.date?.start ?? '').localeCompare(a.date?.start ?? '') || b.batchNo.localeCompare(a.batchNo))
}
