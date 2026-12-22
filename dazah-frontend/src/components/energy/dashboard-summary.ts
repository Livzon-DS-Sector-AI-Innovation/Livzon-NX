import type { EChartsOption } from 'echarts'
import type { WorkbookCell, WorkbookReport } from '@/lib/api/energy-ledger'

export type DashboardPeriod = { year: number; month: number }
export function daysInMonth(year: number, month: number) {
  return new Date(Date.UTC(year, month, 0)).getUTCDate()
}

export function dashboardPeriods(year: number, month: number): DashboardPeriod[] {
  return [-3, -2, -1, 0].map(offset => {
    const date = new Date(year, month - 1 + offset, 1)
    return { year: date.getFullYear(), month: date.getMonth() + 1 }
  })
}
export const STEAM_SHARE_KEY = '5'
export const DAILY_USAGE_GROUPS = [
  { label: '蒸汽', fields: [
    { key: '2', label: '锅炉产气量' }, { key: '3', label: '外供用量' },
    { key: '4', label: '蒸汽合计' }, { key: STEAM_SHARE_KEY, label: '外供蒸汽占比' },
  ] },
  { label: '其他能源用量', fields: [
    { key: '6', label: '电量' }, { key: '7', label: '饮用水' },
    { key: '8', label: '压缩空气' }, { key: '9', label: '7℃冰水' },
    { key: '10', label: '循环水' },
  ] },
] as const
export type DailyUsageField = (typeof DAILY_USAGE_GROUPS)[number]['fields'][number]

function validAmount(cell: WorkbookCell | undefined) {
  if (!cell || !['complete', 'adjusted'].includes(cell.status) || cell.value == null || String(cell.value).trim() === '') return null
  const value = Number(cell.value)
  return Number.isFinite(value) && value >= 0 ? value : null
}

export function summarizeMetric(report: WorkbookReport, key: string) {
  const column = report.columns.find(item => item.key === key)
  const ratio = key === STEAM_SHARE_KEY
  const numbersOnly = Boolean(report.numbers_only)
  const percentageSource = !numbersOnly && ratio && ['%', '％'].includes(column?.unit ?? '')
  const shareBasis = ratio && report.columns.some(item => item.key === '3') && report.columns.some(item => item.key === '4')
  let supplied = 0
  let steamTotal = 0
  let shareDays = 0
  const days = daysInMonth(report.year, report.month)
  const points = Array.from({ length: days }, (_, index) => {
    const date = `${report.year}-${String(report.month).padStart(2, '0')}-${String(index + 1).padStart(2, '0')}`
    const matches = report.rows.filter(row => row.date === date)
    const cells = matches.length === 1 ? matches[0].cells : undefined
    const cell = cells?.[key]
    const amount = column ? validAmount(cell) : null
    const normalized = amount !== null && percentageSource ? amount / 100 : amount
    const value = ratio && !numbersOnly && normalized !== null && normalized > 1 ? null : normalized
    if (shareBasis && value !== null) {
      const part = validAmount(cells?.['3'])
      const total = validAmount(cells?.['4'])
      if (part !== null && total !== null && total > 0 && part <= total) {
        supplied += part
        steamTotal += total
        shareDays += 1
      } else if (numbersOnly) {
        // A cached quotient can be positive even when both inputs are negative.
        return { date, value: null }
      }
    }
    return { date, value }
  })
  const available = points.filter(point => point.value !== null)
  const complete = available.length === days
  const subtotal = !ratio && available.length ? available.reduce((sum, point) => sum + (point.value ?? 0), 0) : null
  const numericShare = ratio && numbersOnly && !shareBasis && available.length > 0
  return { column, points, days, available: available.length, complete, subtotal,
    supplied, steamTotal, numericShare,
    shareDays: numericShare ? available.length : shareDays,
    share: numericShare ? available.reduce((sum, point) => sum + (point.value ?? 0), 0) / available.length : shareDays ? supplied / steamTotal : null,
    total: subtotal, average: subtotal !== null ? subtotal / available.length : null,
    peak: available.length ? available.reduce((best, point) => point.value! > best.value! ? point : best) : null }
}

type DailyMetric = ReturnType<typeof summarizeMetric>

export function excludedDates(metric: DailyMetric) {
  if (!metric.available || metric.complete) return ''
  const ranges: string[] = []
  let start = 0
  metric.points.forEach(({ value }, i, points) => {
    if (value !== null) return
    if (!start) start = i + 1
    if (points[i + 1]?.value === null) return
    ranges.push(start === i + 1 ? String(start) : `${start}–${i + 1}`)
    start = 0
  })
  return `未计入 ${ranges.join('、')} 日`
}

export function summarizeSteamComposition(boiler: DailyMetric, supplied: DailyMetric) {
  let production = 0
  let supply = 0
  let days = 0
  if (boiler.column && supplied.column) {
    const supplies = new Map(supplied.points.map(point => [point.date, point.value]))
    for (const point of boiler.points) {
      const amount = supplies.get(point.date)
      if (point.value === null || amount == null || point.value < 0 || amount < 0) continue
      production += point.value
      supply += amount
      days += 1
    }
  }
  return {
    days,
    parts: [
      { name: '锅炉产气量', value: production },
      { name: '外供用量', value: supply },
    ],
    total: production + supply,
  }
}

const amountFormatter = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 })
const percentFormatter = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 2 })

export function displayMetric(value: number | null, ratio = false) {
  return value === null ? '—' : (ratio ? percentFormatter : amountFormatter).format(value)
}
export function formatPercentagePoint(value: unknown) {
  return typeof value === 'number' && Number.isFinite(value) ? displayMetric(value / 100, true) : '—'
}

export function monthlyOption(label: string, reports: (WorkbookReport | undefined)[], key: string, dailyAverage: boolean, periods: DashboardPeriod[]): EChartsOption {
  const ratio = key === STEAM_SHARE_KEY
  return {
    aria: { enabled: true }, tooltip: { trigger: 'axis', valueFormatter: ratio ? formatPercentagePoint : undefined }, legend: { bottom: 0 },
    grid: { left: 72, right: 24, top: 40, bottom: 52 },
    xAxis: { type: 'category', data: periods.map(period => `${period.year}-${String(period.month).padStart(2, '0')}`) },
    yAxis: { type: 'value', name: ratio ? '%' : '数值' },
    series: [{ name: ratio ? label : `${label}${dailyAverage ? '日均' : '月累计'}`, type: 'bar', barMaxWidth: 44, data: reports.map(report => {
      if (!report) return null
      const metric = summarizeMetric(report, key)
      if (ratio) return metric.share === null ? null : metric.share * 100
      return dailyAverage ? metric.average : metric.total
    }) }],
  }
}
