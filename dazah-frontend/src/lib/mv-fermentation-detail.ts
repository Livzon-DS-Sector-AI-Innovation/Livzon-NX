import type { components } from '@/types/generated/schema'

export type MvFermentationBatch = components['schemas']['MvFermentationBatch']
export type MvFermentationDetails = components['schemas']['MvFermentationDetails']
export type MvFermentationMember = components['schemas']['MvFermentationMember']

export function hasMvMeasurement(batch: MvFermentationBatch) {
  return batch.actual != null || batch.members.some(member => member.actual != null)
}

export function filterMvBatches(
  batches: MvFermentationBatch[],
  filter: 'actual' | 'planned' | 'all',
  query: string,
) {
  const text = query.trim().toUpperCase()
  return batches.filter(batch => {
    const matches = batch.batch_no.toUpperCase().includes(text) ||
      batch.members.some(member => member.batch_no.toUpperCase().includes(text))
    return matches && (filter === 'all' || hasMvMeasurement(batch) === (filter === 'actual'))
  })
}

export function uniqueMvValues(values: (string | null | undefined)[]) {
  return [...new Set(values.filter((value): value is string => Boolean(value)))].join('、') || '—'
}

export function mvDischargeDate(batch: MvFermentationBatch) {
  return batch.actual?.dump_date ?? batch.actual?.dumped_at?.slice(0, 10)
}
