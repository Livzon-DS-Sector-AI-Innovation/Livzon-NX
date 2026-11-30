import { expect, it } from 'vitest'
import type { WorkbookReport } from '@/lib/api/energy-ledger'
import { displayMetric, monthlyOption, summarizeMetric, dashboardPeriods, summarizeSteamComposition } from './dashboard-summary'

function report(month = 7): WorkbookReport {
  return { year: 2026, month, dataset: '日总量', available_count: 31, expected_count: 31,
    columns: [{ key: '6', label: '电日用量', unit: 'kWh', quantity_kind: 'electricity', value_kind: 'usage' }],
    rows: Array.from({ length: new Date(2026, month, 0).getDate() }, (_, index) => ({ date: `2026-${String(month).padStart(2, '0')}-${String(index + 1).padStart(2, '0')}`, cells: { '6': { value: index === 0 ? '0' : '10', status: 'complete' } } })),
  }
}

it('sums one measure, preserves zero and calculates averages using the actual calendar', () => {
  const data = report()
  data.rows.push({ date: '2026-06-30', cells: { '6': { value: '900', status: 'complete' } } })
  expect(summarizeMetric(data, '6')).toMatchObject({ total: 300, average: 300 / 31, available: 31, peak: { date: '2026-07-02', value: 10 } })
  expect(summarizeMetric(report(9), '6')).toMatchObject({ total: 290, average: 290 / 30, days: 30 })
  expect(displayMetric(0)).toBe('0')
  expect(displayMetric(null)).toBe('—')
})

it('builds a rolling comparison through year boundaries without fixing sample dates', () => {
  expect(dashboardPeriods(2028, 2)).toEqual([
    { year: 2027, month: 11 }, { year: 2027, month: 12 },
    { year: 2028, month: 1 }, { year: 2028, month: 2 },
  ])
})
it.each([null, '', 'Infinity', '-1'])('excludes invalid %s and calculates totals and averages from valid days', value => {
  const data = report(); data.rows[1].cells['6'].value = value
  expect(summarizeMetric(data, '6')).toMatchObject({ total: 290, subtotal: 290, average: 290 / 30, available: 30, complete: false })
  expect(summarizeMetric(data, '6').points[1].value).toBeNull()
})
it('rejects missing/duplicate dates, source errors and missing columns', () => {
  const data = report(); data.rows.push(data.rows[0])
  expect(summarizeMetric(data, '6')).toMatchObject({ total: 300, average: 10, available: 30 })
  data.rows.pop(); data.rows.pop()
  expect(summarizeMetric(data, '6').available).toBe(30)
  data.rows[0].cells['6'].status = 'source_formula_error'
  expect(summarizeMetric(data, '6').available).toBe(29)
  expect(summarizeMetric(data, 'unknown').available).toBe(0)
})
it('compares partial months while leaving unavailable and unit-mismatched months as gaps', () => {
  const changed = report(9); changed.columns[0].unit = '万kWh'
  const partial = report(10); partial.rows.pop()
  expect(monthlyOption('电量', 'kWh', [report(), undefined, changed, partial], '6', false, dashboardPeriods(2026, 10))).toMatchObject({ series: [{ data: [300, null, null, 290] }] })
  expect(monthlyOption('电量', 'kWh', [partial], '6', true, [{ year: 2026, month: 10 }])).toMatchObject({ series: [{ data: [290 / 30] }] })
  expect(monthlyOption('电量', 'kWh', [report()], '6', true, [{ year: 2026, month: 7 }])).toMatchObject({ yAxis: { name: 'kWh/日' }, series: [{ data: [300 / 31] }] })
  expect(monthlyOption('电量', '待确认', [report()], '6', false, dashboardPeriods(2026, 10))).toMatchObject({ yAxis: { name: '数值' } })
})

it('counts a single zero day as valid and leaves a month with no valid days empty', () => {
  const data = report(); data.rows = data.rows.slice(0, 1)
  expect(summarizeMetric(data, '6')).toMatchObject({ total: 0, average: 0, available: 1, complete: false })
  data.rows = []
  expect(summarizeMetric(data, '6')).toMatchObject({ total: null, average: null, available: 0 })
})

it('uses the 28 filled days rather than the 31 calendar days for an ongoing month', () => {
  const data = report(); data.rows = data.rows.slice(0, 28)
  expect(summarizeMetric(data, '6')).toMatchObject({ total: 270, average: 270 / 28, available: 28, days: 31 })
})

it('pools matched steam quantities and keeps daily percentages and unavailable months separate', () => {
  const data = report()
  data.columns = [
    { key: '3', label: '外供用量', unit: 't', quantity_kind: 'mass', value_kind: 'usage' },
    { key: '4', label: '合计', unit: 't', quantity_kind: 'mass', value_kind: 'usage' },
    { key: '5', label: '外供蒸汽占比', unit: '比例', quantity_kind: 'ratio', value_kind: 'usage' },
  ]
  const rows = [
    { supplied: '0', total: '100', share: '0', status: 'complete' },
    { supplied: '80', total: '200', share: '0.4', status: 'complete' },
    { supplied: '9', total: '100', share: '0.09', status: 'pending_review' },
    { supplied: '0', total: '0', share: null, status: 'zero_denominator' },
    { supplied: null, total: '100', share: '0.1', status: 'complete' },
  ]
  data.rows = rows.map(({ supplied, total, share, status }, index) => ({
    date: `2026-07-0${index + 1}`,
    cells: {
      '3': { value: supplied, status: supplied === null ? 'missing_dependency' : 'complete' },
      '4': { value: total, status: 'complete' },
      '5': { value: share, status },
    },
  }))

  const summary = summarizeMetric(data, '5')
  expect(summary).toMatchObject({ unit: '%', share: 80 / 300, shareDays: 2, total: null, average: null, available: 3 })
  expect(summary.points.slice(0, 5).map(point => point.value)).toEqual([0, 0.4, null, null, 0.1])
  expect(displayMetric(summary.share, true)).toBe('26.67%')
  expect(monthlyOption('外供蒸汽占比', '%', [undefined, data], '5', true, dashboardPeriods(2026, 7))).toMatchObject({
    yAxis: { name: '%' }, series: [{ name: '外供蒸汽占比', data: [null, 80 / 300 * 100] }],
  })

  data.columns[2].unit = '%'
  data.rows[1].cells['5'].value = '40'
  expect(summarizeMetric(data, '5').points[1].value).toBe(0.4)
})

it('builds the steam composition from paired source days in comparable units', () => {
  const data = report()
  data.columns = [
    { key: '2', label: '锅炉产气量', unit: 't', quantity_kind: 'mass', value_kind: 'usage' },
    { key: '3', label: '外供用量', unit: 't', quantity_kind: 'mass', value_kind: 'usage' },
  ]
  data.rows = [
    { date: '2026-07-01', cells: { '2': { value: '90', status: 'complete' }, '3': { value: '10', status: 'complete' } } },
    { date: '2026-07-02', cells: { '2': { value: '200', status: 'complete' }, '3': { value: '20', status: 'pending_review' } } },
    { date: '2026-07-03', cells: { '2': { value: '100', status: 'complete' }, '3': { value: '0', status: 'complete' } } },
  ]
  const getComposition = () => summarizeSteamComposition(summarizeMetric(data, '2'), summarizeMetric(data, '3'))
  expect(getComposition()).toEqual({ days: 2, total: 200, parts: [
    { name: '锅炉产气量', value: 190 }, { name: '外供用量', value: 10 },
  ] })
  data.columns[1].unit = 'kg'
  expect(getComposition()).toMatchObject({ days: 0, total: 0 })
})
