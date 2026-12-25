import { workbookDatasetName, DAILY_USAGE_DATASET, type WorkbookCell, type WorkbookReport } from '@/lib/api/energy-ledger'
import { decimalParts, readableWorkbookNumber } from './workbook-view'

type Column = WorkbookReport['columns'][number]
export type Quality = 'missing' | 'abnormal' | 'later' | 'valid' | 'excluded'
export const qualityNames = { missing: '缺填', abnormal: '异常', later: '未到期', valid: '已取得', excluded: '不适用' }
export const factoryToday = () => new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai' }).format(new Date())

export function isTemperature(column?: Column) {
  return column?.quantity_kind === 'temperature' || /温度/.test(column?.label ?? '')
}

export function quality(cell: WorkbookCell | undefined, date: string, today: string, column?: Column): Quality {
  if (cell?.status === 'not_applicable') return 'excluded'
  if (!cell || ['missing_reading', 'missing_dependency', 'source_blank'].includes(cell.status)) return date < today ? 'missing' : 'later'
  if (['complete', 'adjusted'].includes(cell.status)) {
    if (cell.edit_input?.kind === 'text' && cell.edit_input.content?.trim()) return 'valid'
    if (cell.value == null) return date < today ? 'missing' : 'later'
    if (Number.isFinite(Number(cell.value)) && (Number(cell.value) >= 0 || isTemperature(column))) return 'valid'
  }
  return 'abnormal'
}

export function coverage(report: WorkbookReport, today: string) {
  const counts = { missing: 0, abnormal: 0, later: 0, valid: 0, excluded: 0 }
  for (const row of report.rows) for (const column of report.columns) counts[quality(row.cells[column.key], row.date, today, column)]++
  return { ...counts, expected: counts.valid + counts.missing + counts.abnormal }
}

export const metrics = ['月度统计', '日均', '最大', '最小', '首值', '末值', '有效天数'] as const
export type Metric = typeof metrics[number]

// Scale decimal strings before arithmetic so large meter readings retain their fractional part.
function decimal(value: bigint, divisor: bigint, precision: number) {
  const factor = BigInt(10) ** BigInt(precision)
  const rounded = ((value < 0 ? -value : value) * factor + divisor / BigInt(2)) / divisor
  const digits = rounded.toString().padStart(precision + 1, '0')
  const text = precision ? digits.slice(0, -precision) + '.' + digits.slice(-precision) : digits
  return readableWorkbookNumber((value < 0 && rounded ? '-' : '') + text.replace(/(\.\d*?)0+$/, '$1').replace(/\.$/, ''))
}

export function monthlyStat(report: WorkbookReport, column: Column, metric: Metric, today: string) {
  const daily = workbookDatasetName(report.dataset) === DAILY_USAGE_DATASET
  const steam = daily && column.key === '5'
  const instantaneous = isTemperature(column) || column.quantity_kind === 'pressure' || /压力/.test(column.label)
  const reading = !instantaneous && column.value_kind === 'reading' && report.dataset !== '电量'
  const ratio = steam || column.quantity_kind === 'ratio' || /占比|比例|[%％]/.test(column.label + column.unit)
  const nonAdditive = instantaneous || /差值|差额|排空/.test(column.label)
  const additive = !reading && !ratio && !nonAdditive && (daily || ['volume', 'heat', 'mass', 'electricity'].includes(column.quantity_kind) ||
    ['电量', '饮用水量', '蒸汽量', '冰水量', '空气量', '循环水量'].includes(report.dataset))
  const values = []
  let expected = 0
  for (const row of report.rows) {
    const cell = row.cells[column.key]
    const state = quality(cell, row.date, today, column)
    if (state === 'excluded' || state === 'later') continue
    expected++
    if (state !== 'valid' || cell?.value == null) continue
    const value = decimalParts(String(cell.value))
    if (!value) continue
    if (metric === '月度统计' && steam) {
      const part = row.cells['3'], total = row.cells['4']
      if ([part, total].some(item => quality(item, row.date, today) !== 'valid' || item?.value == null)) continue
      const numerator = decimalParts(String(part.value)), denominator = decimalParts(String(total.value))
      if (!numerator || !denominator || Number(part.value) > Number(total.value) || !Number(total.value)) continue
      values.push({ value: numerator, denominator })
    } else values.push({ value, denominator: undefined })
  }
  const count = values.length
  const days = count + '/' + expected + ' 天'
  if (metric === '有效天数' || !count) return { text: metric === '有效天数' ? days : '—', days }
  const scale = Math.max(0, ...values.flatMap(item => [item.value.scale, item.denominator?.scale ?? 0]))
  const fixed = (item: { coefficient: bigint; scale: number }) => item.coefficient * BigInt(10) ** BigInt(scale - item.scale)
  const numbers = values.map(item => fixed(item.value))
  const sum = numbers.reduce((a, b) => a + b)
  const divisor = BigInt(10) ** BigInt(scale)
  const show = (amount: bigint) => decimal(amount, divisor, scale)
  let text = '—'
  if (metric === '首值') text = show(numbers[0])
  else if (metric === '末值') text = show(numbers[count - 1])
  else if (metric === '最大') text = show(numbers.reduce((a, b) => a > b ? a : b))
  else if (metric === '最小') text = show(numbers.reduce((a, b) => a < b ? a : b))
  else if (metric === '日均' && !ratio && !reading) text = decimal(sum, divisor * BigInt(count), 4)
  else if (metric === '月度统计') {
    if (steam) text = decimal(sum * BigInt(100), values.reduce((n, item) => n + (item.denominator ? fixed(item.denominator) : BigInt(0)), BigInt(0)), 2) + '%'
    else if (reading && count > 1) text = '差 ' + show(numbers[count - 1] - numbers[0])
    else if (additive) text = '合 ' + show(sum)
    else if (!ratio && instantaneous) text = '均 ' + decimal(sum, divisor * BigInt(count), 4)
  }
  return { text, days }
}
