import dayjs from 'dayjs'
import type { ScheduleDailyOverview } from '@/types/production'

export type YieldMode = 'batch' | 'sum' | 'average'
function combinedMembers(batch: string) {
  const [left, suffix] = batch.split('/')
  return suffix ? [left, /^\d+$/.test(suffix) ? left.slice(0, -suffix.length) + suffix : suffix] : []
}

export function yieldPoints(data: ScheduleDailyOverview, includeCombined = false) {
  const covered = new Set(data.batches.flatMap(b => b.batch_no.includes('/') && b.dumped_at && b.yield_kg != null
    ? combinedMembers(b.batch_no) : []))
  return data.batches.flatMap(({ batch_no, members, dumped_at, yield_kg }) => {
    if (!dumped_at || yield_kg == null) return []
    // 合录总量保留在明细中，不能算作某个罐的单批产量。
    if (covered.has(batch_no) || (!includeCombined && (batch_no.includes('/') || members.some(member => member !== batch_no)))) return []
    const date = dumped_at.slice(0, 10)
    if (date < data.date_from || date > data.date_to) return []
    return [{ batch: batch_no, at: dumped_at, date, kg: yield_kg }]
  }).sort((a, b) => a.at.localeCompare(b.at) || a.batch.localeCompare(b.batch))
}

export type YieldPoint = ReturnType<typeof yieldPoints>[number]
export function yieldGroups(points: YieldPoint[], mode: YieldMode, monthly: boolean) {
  const groups = new Map<string, YieldPoint[]>()
  for (const p of points) {
    const key = mode === 'batch' ? p.date + ' · ' + p.batch : p.date.slice(0, monthly ? 7 : 10)
    const group = groups.get(key) ?? []
    group.push(p)
    groups.set(key, group)
  }
  return Array.from(groups, ([label, records]) => ({
    label, records, kg: records.reduce((s, p) => s + p.kg, 0) / (mode === 'average' ? records.length : 1),
  }))
}

export function monthlyComparison(days: YieldComparisonDay[]) {
  const months = new Map<string, YieldComparisonDay>()
  for (const d of days) {
    const date = d.date.slice(0, 7)
    const month: YieldComparisonDay = months.get(date) ?? { date }
    for (const period of ['current', 'prior'] as const) {
      const amount = d[period]
      if (amount) month[period] = { sum: (month[period]?.sum ?? 0) + amount.sum, count: (month[period]?.count ?? 0) + amount.count }
    }
    months.set(date, month)
  }
  return [...months.values()]
}

type DayYield = { count: number; sum: number }
export type YieldComparisonDay = { date: string; current?: DayYield; prior?: DayYield }

/** 先按实际日期配对。闰年的 2 月 29 日没有同期时留空，不并入 2 月 28 日。 */
export function compareYieldDays(
  current: YieldPoint[], prior: YieldPoint[], from: string, to: string,
): YieldComparisonDay[] {
  const days = new Map<string, YieldComparisonDay>()
  function add(points: YieldPoint[], period: 'current' | 'prior') {
    for (const point of points) {
      let date = point.date
      if (period === 'prior') {
        const aligned = dayjs(date).add(1, 'year').format('YYYY-MM-DD')
        if (aligned.slice(5) !== date.slice(5)) continue
        date = aligned
      }
      if (date < from || date > to) continue
      const day: YieldComparisonDay = days.get(date) ?? { date }
      const amount = day[period] ?? { count: 0, sum: 0 }
      amount.count++
      amount.sum += point.kg
      day[period] = amount
      days.set(date, day)
    }
  }
  add(current, 'current')
  add(prior, 'prior')
  const dates = [...days.keys()].sort()
  if (!dates.length) return []
  const start = dayjs(dates[0])
  const length = dayjs(dates[dates.length - 1]).diff(start, 'day') + 1
  return Array.from({ length }, (_, index) => {
    const date = start.add(index, 'day').format('YYYY-MM-DD')
    return days.get(date) ?? { date }
  })
}
