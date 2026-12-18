import dayjs from 'dayjs'
import type { Fa450SourceRow } from './fa450-source'
import { normalizeFa450Batch } from './fa450-source'
import type { MvFermentationBatch } from './mv-fermentation-detail'

export const STATIN_PRODUCTS = { MV: '美伐他汀', LV: '洛伐他汀' } as const
export type StatinProduct = keyof typeof STATIN_PRODUCTS

const PRODUCT_PATHS = {
  MV: '/production/batches/data/mevastatin',
  LV: '/production/batches/data/lovastatin',
}

export function isStatinProduct(value: string): value is StatinProduct {
  return value === 'MV' || value === 'LV'
}

export function statinBatchHref(product: StatinProduct, batch?: string) {
  const path = PRODUCT_PATHS[product]
  return batch ? `${path}?${new URLSearchParams({ batch })}` : path
}

export function findStatinBatch(batches: readonly MvFermentationBatch[], batchNo: string) {
  const key = normalizeFa450Batch(batchNo)
  const exact = batches.find(batch => normalizeFa450Batch(batch.batch_no) === key)
  if (exact) return exact
  const matching = batches.filter(batch => batch.members.some(member =>
    normalizeFa450Batch(member.batch_no) === key,
  ))
  return matching.length === 1 ? matching[0] : undefined
}

export function statinTanks(values: readonly (string | null | undefined)[]) {
  return [...new Set(values.flatMap(value => normalizeFa450Batch(value ?? '').split(/[,，、;；/\s]+/))
    .filter(value => value !== '' && value !== '—' && value !== '-'))]
}

export function statinWorkbookDate(value: string | undefined) {
  const match = /^(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})(?:日|[ T]|$)/.exec(value?.trim() ?? '')
  if (!match) return undefined
  const date = `${match[1]}-${match[2].padStart(2, '0')}-${match[3].padStart(2, '0')}`
  return dayjs(date).format('YYYY-MM-DD') === date ? date : undefined
}

export function statinTankUsage(batch: MvFermentationBatch, sourceRows: readonly Fa450SourceRow[] = []) {
  const plannedFermenters = statinTanks(batch.members.map(member => member.fermenter))
  const planned = statinTanks(batch.members.flatMap(member => [member.fermenter, member.transfer_tank, member.discharge_tank]))
  // In the MV source workbook only summary column U is the actual fermenter.
  const actual = statinTanks(sourceRows.filter(row => row.section === 'summary').map(row => row.values.U))
  return {
    planned,
    actual,
    needsReview: plannedFermenters.length > 0 && actual.some(tank => !plannedFermenters.includes(tank)),
  }
}
