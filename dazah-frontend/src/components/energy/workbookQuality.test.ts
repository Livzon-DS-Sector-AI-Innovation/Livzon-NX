import { expect, it } from 'vitest'
import type { WorkbookReport } from '@/lib/api/energy-ledger'
import { coverage, monthlyStat, quality } from './workbookQuality'

const today = '2026-07-04'
const month: WorkbookReport = {
  numbers_only: false, year: 2026, month: 7, dataset: '日用量', expected_count: 9, available_count: 6,
  columns: ['3', '4', '5'].map(key => ({ key, label: key, value_kind: 'usage', unit: '', quantity_kind: '' })),
  rows: [['1', '2', '0.5'], ['0', '8', '0'], [null, null, null]].map((values, index) => ({
    date: '2026-07-0' + (index + 1), cells: Object.fromEntries(values.map((value, n) => [String(n + 3), { value, status: value == null ? 'missing_dependency' : 'complete' }])),
  })),
}

it('counts only due gaps and keeps zero, unavailable and review states distinct', () => {
  expect(coverage(month, '2026-07-03')).toMatchObject({ expected: 6, valid: 6, later: 3, missing: 0 })
  expect(coverage(month, today)).toMatchObject({ expected: 9, valid: 6, missing: 3 })
  expect(quality({ status: 'not_applicable' }, today, today)).toBe('excluded')
  for (const status of ['pending_review', 'negative_usage', 'abnormal_dependency', 'source_formula_error', 'complete']) {
    expect(quality({ status, value: '-1' }, today, today)).toBe('abnormal')
  }
})

it('uses matched daily steam totals, reports partial days and never adds percentages', () => {
  expect(monthlyStat(month, month.columns[2], '月度统计', today)).toEqual({ text: '10%', days: '2/3 天' })
  expect(monthlyStat(month, month.columns[2], '日均', today).text).toBe('—')
  expect(monthlyStat(month, month.columns[0], '日均', today).text).toBe('0.5')
  expect(monthlyStat(month, month.columns[1], '最大', today).text).toBe('8')
  expect(monthlyStat(month, month.columns[0], '最小', today).text).toBe('0')
  expect(monthlyStat(month, month.columns[1], '月度统计', today).text).toBe('合 10')
})

it('averages temperature observations including below-zero readings', () => {
  const column = { ...month.columns[0], label: '出口温度', quantity_kind: 'temperature' }
  const report = { ...month, rows: ['-5', '1'].map((value, i) => ({
    date: month.rows[i].date, cells: { '3': { value, status: 'complete' } },
  })) }
  expect(monthlyStat(report, column, '月度统计', today)).toEqual({ text: '均 -2', days: '2/2 天' })
})

it('subtracts chronological meter endpoints exactly and excludes abnormal readings', () => {
  const meter = { ...month.columns[0], value_kind: 'reading' as const }
  const report = { ...month, dataset: '饮用水码', rows: ['9007199254740993.00000001', '9007199254740993.00000002', '-1'].map((value, index) => ({
    date: month.rows[index].date, cells: { '3': { value, status: 'complete' } },
  })) }
  expect(monthlyStat(report, meter, '月度统计', today)).toEqual({ text: '差 0.00000001', days: '2/3 天' })
  expect(monthlyStat(report, meter, '首值', today).text).toBe('9,007,199,254,740,993.00000001')
  expect(monthlyStat(report, meter, '日均', today).text).toBe('—')
})
