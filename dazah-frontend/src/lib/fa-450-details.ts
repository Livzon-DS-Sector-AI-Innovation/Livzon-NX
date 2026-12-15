import type { components } from '@/types/generated/schema'
import type { FermentationRecord } from '@/types/fermentation'

type Actual = components['schemas']['Fa450BatchActual']

export type Fa450Batch = {
  id: string
  batch_no: string
  fermenter: string | null
  entry_date?: string | null
  discharge_date?: string | null
  tank_yield?: number | null
  status?: string | null
  remarks?: string | null
  attachment?: string | null
  record?: FermentationRecord
  actual?: Actual
  sourceBatch?: string
}

export function mergeFa450Batches(records: FermentationRecord[], actuals: Actual[]): Fa450Batch[] {
  const recordCounts = new Map<string, number>()
  for (const record of records) {
    recordCounts.set(record.batch_no, (recordCounts.get(record.batch_no) ?? 0) + 1)
  }
  const byBatch = new Map(actuals.map(actual => [actual.batch_no, actual]))
  const linked = new Set<string>()
  const merged: Fa450Batch[] = records.map(record => {
    const actual = recordCounts.get(record.batch_no) === 1 ? byBatch.get(record.batch_no) : undefined
    if (actual) linked.add(actual.batch_no)
    return {
      ...record,
      record,
      actual,
      discharge_date: actual?.dumped_at?.slice(0, 10) ?? actual?.dump_date ?? record.discharge_date,
      tank_yield: actual?.yield_kg ?? record.tank_yield,
    }
  })
  for (const actual of actuals) {
    if (linked.has(actual.batch_no)) continue
    merged.push({
      id: `actual-${actual.batch_no}`,
      batch_no: actual.batch_no,
      fermenter: null,
      entry_date: actual.inoculated_at?.slice(0, 10),
      discharge_date: actual.dumped_at?.slice(0, 10) ?? actual.dump_date,
      tank_yield: actual.yield_kg,
      status: actual.dump_date || actual.dumped_at ? 'completed' : null,
      actual,
    })
  }
  return merged.sort((a, b) =>
    (b.entry_date || b.discharge_date || '').localeCompare(a.entry_date || a.discharge_date || ''),
  )
}
