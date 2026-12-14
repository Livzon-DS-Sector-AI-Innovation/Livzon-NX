import { normalizeFa450Batch, type Fa450Snapshot, type Fa450SourceRow } from './fa450-source'
import type { MvFermentationBatch } from './mv-fermentation-detail'
import { findStatinBatch, statinTanks, statinWorkbookDate } from './statin-batches'

export type LvWorkbookActual = {
  batchNo: string
  tanks: string[]
  entryDate?: string
  dischargeDate?: string
  sourceYield?: string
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
    sourceYield: row.values.BB?.trim(), row: row.row,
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
