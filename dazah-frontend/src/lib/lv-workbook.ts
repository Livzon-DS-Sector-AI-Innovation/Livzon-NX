import { comparableKg, normalizeFa450Batch, type Fa450Snapshot, type Fa450SourceRow } from './fa450-source'
import type { MvFermentationBatch } from './mv-fermentation-detail'
import { findStatinBatch, statinTanks, statinWorkbookDate } from './statin-batches'

export type LvWorkbookActual = {
  batchNo: string
  tanks: string[]
  entryDate?: string
  dischargeDate?: string
  yieldKg?: number
  row: number
}

export function indexLvWorkbookRows(batches: MvFermentationBatch[], snapshot: Fa450Snapshot | null) {
  const matches = new Map<string, string | undefined>()
  const countsBySheet = new Map<Fa450SourceRow['section'], Map<string, Fa450SourceRow[]>>()
  for (const row of snapshot?.rows ?? []) {
    const number = normalizeFa450Batch(row.batch)
    const perSheet = countsBySheet.get(row.section) ?? new Map<string, Fa450SourceRow[]>()
    const sameRow = perSheet.get(number) ?? []
    sameRow.push(row)
    perSheet.set(number, sameRow)
    countsBySheet.set(row.section, perSheet)
  }
  const source = new Map<string, Fa450SourceRow[]>()
  for (const [section, rowsByBatch] of countsBySheet) {
    for (const [number, rows] of rowsByBatch) {
      // The summary drives equipment history and must have a single clear match.
      if (section === 'summary' && rows.length !== 1) continue
      if (!matches.has(number)) matches.set(number, findStatinBatch(batches, number)?.batch_no)
      const target = matches.get(number)
      if (!target) continue
      const assigned = source.get(target) ?? []
      assigned.push(...rows)
      source.set(target, assigned)
    }
  }
  return source
}

export function lvWorkbookActuals(rows: Fa450SourceRow[]): LvWorkbookActual[] {
  return rows.filter(row => row.section === 'summary').map(row => ({
    batchNo: normalizeFa450Batch(row.batch), tanks: statinTanks([row.values.V]),
    entryDate: statinWorkbookDate(row.values.W), dischargeDate: statinWorkbookDate(row.values.AR),
    yieldKg: comparableKg(row.values.BB), row: row.row,
  }))
}

export function indexLvWorkbookActuals(batches: MvFermentationBatch[], snapshot: Fa450Snapshot | null) {
  return new Map([...indexLvWorkbookRows(batches, snapshot)].flatMap(([batchNo, rows]) => {
    const actuals = lvWorkbookActuals(rows)
    return actuals.length ? [[batchNo, actuals] as const] : []
  }))
}

export function lvTankNeedsReview(batch: MvFermentationBatch, actual: LvWorkbookActual) {
  const member = batch.members.find(item => normalizeFa450Batch(item.batch_no) === actual.batchNo)
  const planned = statinTanks(member ? [member.fermenter] : batch.members.map(item => item.fermenter))
  return !!planned.length && actual.tanks.some(tank => !planned.includes(tank))
}

export function lvBatchYields(batch: MvFermentationBatch, rows: LvWorkbookActual[]) {
  // A combined batch and each of its members have distinct measurements.
  function workbookKg(batchNo: string) {
    const row = rows.find(item => item.batchNo === normalizeFa450Batch(batchNo))
    if (!row?.tanks.length || lvTankNeedsReview(batch, row)) return undefined
    return row.yieldKg
  }

  const total = batch.actual?.yield_kg ?? workbookKg(batch.batch_no)
  const members = new Map<string, number>()
  if (batch.members.length > 1) {
    for (const member of batch.members) {
      const kg = member.actual?.yield_kg ?? workbookKg(member.batch_no)
      if (kg != null) members.set(member.batch_no, kg)
    }
  }
  return { total, members }
}
