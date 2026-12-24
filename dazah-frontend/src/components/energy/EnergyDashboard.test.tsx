/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { App, ConfigProvider, theme } from 'antd'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { WorkbookReport } from '@/lib/api/energy-ledger'

const state = vi.hoisted(() => ({ failure: '', mixed: false, dark: false, pending: false, gap: false, empty: false, emptyMonth: '', noReadings: false, importedNegatives: false, filledDays: 31, delta: 0, query: 'year=2026&month=7', listeners: new Set<() => void>() }))
vi.mock('next/navigation', async () => {
  const { useSyncExternalStore } = await import('react')
  return { useSearchParams: () => new URLSearchParams(useSyncExternalStore(
    listener => { state.listeners.add(listener); return () => { state.listeners.delete(listener) } },
    () => state.query,
    () => state.query,
  )) }
})
vi.mock('@/lib/useAppearance', () => ({ useAppearance: () => ({ resolved: state.dark ? 'dark' : 'light' }) }))
vi.mock('echarts-for-react/lib/core', () => ({ default: ({ option, theme: appearance }: { option: { series?: { type: string; name: string; data: unknown[] }[] }; theme?: string }) => <div data-chart={option.series?.[0]?.type} data-series={option.series?.[0]?.name} data-values={JSON.stringify(option.series?.[0]?.data)} data-theme={appearance || 'light'} /> }))
vi.mock('@/lib/api/energy-ledger', async importOriginal => {
  const original = await importOriginal<typeof import('@/lib/api/energy-ledger')>()
  return { ...original, ledgerRequest: vi.fn(async (path: string) => {
    if (state.pending) return new Promise(() => {})
    const params = new URLSearchParams(path.split('?')[1])
    if (params.get('month') === state.failure) throw new Error('无权查看当前表')
    const data = workbook(Number(params.get('month')), params.get('dataset')!, Number(params.get('year')))
    if (state.mixed && data.month === 6) {
      data.numbers_only = true
      data.columns[0].unit = '原表数值单位'
      data.columns[4].unit = '待确认'
      for (const row of data.rows) {
        row.cells['2'].value = '140'
        row.cells['3'].value = '60'
        row.cells['4'].value = '200'
        row.cells['5'].value = '0.3'
      }
    }
    if (state.importedNegatives) {
      data.numbers_only = true
      for (const row of data.rows.slice(-2)) row.cells['9'].value = '-1000000'
    }
    return state.empty || params.get('month') === state.emptyMonth ? { ...data, columns: [], rows: [], available_count: 0, expected_count: 0 } : data
  }) }
})
import { ledgerRequest } from '@/lib/api/energy-ledger'
import { EnergyDashboard } from './EnergyDashboard'

const fields = ['2', '3', '4', '5', '6', '7', '8', '9', '10']
const steamValues: Record<string, string> = { '2': '90', '3': '10', '4': '100', '5': '0.1' }

function workbook(month: number, dataset = '日用量', year = 2026): WorkbookReport {
  const days = new Date(year, month, 0).getDate()
  return { numbers_only: false, dataset, year, month, available_count: days, expected_count: days,
    columns: fields.map(key => ({ key, label: key === '6' ? '电日用量' : '用量', unit: key === '5' ? '比例' : key === '6' ? 'kWh' : 'm³', quantity_kind: key === '5' ? 'ratio' : 'volume', value_kind: dataset.endsWith('码') ? 'reading' : 'usage' })),
    rows: Array.from({ length: days }, (_, index) => ({ date: `${year}-${String(month).padStart(2, '0')}-${String(index + 1).padStart(2, '0')}`, cells: Object.fromEntries(fields.map(key => [key, { value: state.noReadings || index >= state.filledDays ? null : steamValues[key] ?? String(index + state.delta), status: state.noReadings || index >= state.filledDays ? 'missing_reading' : state.gap && month === 7 && key === '6' && index === 1 ? 'source_formula_error' : 'complete' }])) })),
  }
}
let root: Root | undefined
let client: QueryClient
let host: HTMLDivElement
async function settle() { await act(async () => { await new Promise(resolve => setTimeout(resolve, 70)) }) }
async function render(dark: boolean) {
  state.dark = dark
  await act(async () => root!.render(<QueryClientProvider client={client}><ConfigProvider theme={{ algorithm: dark ? theme.darkAlgorithm : theme.defaultAlgorithm }}><App><EnergyDashboard /></App></ConfigProvider></QueryClientProvider>))
  await settle(); await settle()
}
async function mount(dark = false) {
  host = document.createElement('div'); document.body.append(host); root = createRoot(host)
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  await render(dark)
  return host
}
beforeEach(() => {
  const replace = window.history.replaceState.bind(window.history)
  vi.spyOn(window.history, 'replaceState').mockImplementation((data, unused, url) => {
    replace(data, unused, url)
    state.query = window.location.search.slice(1)
    state.listeners.forEach(listener => listener())
  })
})
afterEach(async () => { await act(async () => root?.unmount()); client?.clear(); document.body.replaceChildren(); vi.clearAllMocks(); vi.restoreAllMocks(); vi.useRealTimers(); state.failure = ''; state.mixed = false; state.pending = false; state.gap = false; state.empty = false; state.emptyMonth = ''; state.noReadings = false; state.importedNegatives = false; state.filledDays = 31; state.delta = 0; state.query = 'year=2026&month=7'; window.history.replaceState(null, '', '/') })

it.each([false, true])('shows the energy overview without the automatic calculation notice (dark=%s)', async dark => {
  await mount(dark)
  expect(host.querySelector('[aria-label="月度能源概览"]')).not.toBeNull()
  expect(host.querySelectorAll('button[aria-pressed]')).toHaveLength(9)
  expect(host.querySelectorAll('button[data-agent-record]')).toHaveLength(9)
  expect(host.querySelectorAll('[data-chart]')).toHaveLength(4)
  expect(host.textContent).not.toContain('六张原始表填写后，关联用量、日总量及车间表自动计算')
  expect(host.querySelector('[data-platform-notice="info"]')).toBeNull()
})

it.each([false, true])('groups all nine daily usage fields and reads the four relevant months (dark=%s)', async dark => {
  await mount(dark)
  expect(host.querySelectorAll('[aria-label="蒸汽"] button[aria-pressed]')).toHaveLength(4)
  expect(host.querySelectorAll('[aria-label="其他能源用量"] button[aria-pressed]')).toHaveLength(5)
  expect(host.querySelectorAll('[data-chart]')).toHaveLength(4)
  expect(host.querySelector('[data-chart=pie]')).not.toBeNull()
  expect(host.textContent).toContain('7 月能源概览')
  expect(host.querySelector('[aria-label="年份"]')).not.toBeNull()
  expect(host.querySelector('[aria-label="月份"]')).not.toBeNull()
  expect(host.textContent).not.toContain('7—10 月连续数据')
  expect(host.textContent).toContain('电量每日趋势')
  const paths = vi.mocked(ledgerRequest).mock.calls.map(([path]) => path)
  expect(paths).toHaveLength(4)
  expect(paths.every(path => !path.includes('baseline') && path.startsWith('/reporting/workbook?'))).toBe(true)
  expect(paths.map(path => new URLSearchParams(path.split('?')[1]).get('dataset'))).toEqual(Array(4).fill('日用量'))
  expect(paths.map(path => new URLSearchParams(path.split('?')[1]).get('month'))).toEqual(['7', '4', '5', '6'])
  expect([...host.querySelectorAll('[data-chart]')].every(chart => chart.getAttribute('data-theme') === (dark ? 'dark' : 'light'))).toBe(true)
  const water = [...host.querySelectorAll<HTMLButtonElement>('button[aria-pressed]')].find(button => button.textContent?.includes('饮用水'))!
  await act(async () => water.click())
  expect(host.textContent).toContain('饮用水每日趋势')
  expect(water.getAttribute('aria-pressed')).toBe('true')
})
it('shows multiple chart views without expandable details or other workbook requests', async () => {
  await mount()
  expect(host.textContent).not.toMatch(/查看日用量明细|电量每日数值|查看月度数值/)
  expect(host.querySelector('.ant-collapse, table')).toBeNull()
  expect(host.textContent).toContain('蒸汽来源构成')
  expect(host.textContent).toContain('数据覆盖')
  expect(JSON.parse(host.querySelector('[data-chart=pie]')?.getAttribute('data-values') ?? '[]')).toEqual([
    { name: '锅炉产气量', value: 2790 }, { name: '外供用量', value: 310 },
  ])
  expect(JSON.parse(host.querySelector('[data-series="有效天数"]')?.getAttribute('data-values') ?? '[]')).toEqual(Array(9).fill(31))
  expect(vi.mocked(ledgerRequest)).toHaveBeenCalledTimes(4)
})
it('displays steam share as a percentage in the daily and period views', async () => {
  await mount()
  const share = [...host.querySelectorAll<HTMLButtonElement>('button[aria-pressed]')].find(button => button.textContent?.includes('外供蒸汽占比'))
  expect(share?.textContent).toContain('10%')
  await act(async () => share?.click())
  expect(host.textContent).toContain('外供蒸汽占比每日趋势')
  expect(host.textContent).toContain('月占比')
  expect(host.querySelector('[aria-label="月度对比口径"]')).toBeNull()
  expect(JSON.parse(host.querySelector('[data-chart=bar]')?.getAttribute('data-values') ?? '[]')).toEqual([10, 10, 10, 10])
})
it('opens the current year from the dashboard menu and lets users switch to the current month', async () => {
  state.query = ''
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-09-14T00:00:00+08:00'))
  await mount()
  expect([...host.querySelectorAll('[aria-label="仪表盘视图"] .ant-segmented-item')].map(item => item.textContent)).toEqual(['年度概览', '月度概览'])
  expect(host.querySelector('[aria-label="年度能源概览"]')?.textContent).toContain('2026 年能源概览')
  expect(host.querySelector('[aria-label="月份"]')).toBeNull()
  await chooseSegment('月度概览')
  expect(host.textContent).toContain('9 月能源概览')
  expect(host.textContent).not.toContain('连续日趋势')
  const values = JSON.parse(host.querySelector('[data-chart=line]')!.getAttribute('data-values')!)
  expect(values).toHaveLength(30)
  expect(host.textContent).toContain('已统计 30 天')
})
it.each(['year=2025&month=7', 'year=2026&month=11', 'year=2028&month=2'])('reads live configured data for %s without a sample-period restriction', async query => {
  state.query = query
  await mount()
    expect(host.querySelectorAll('[data-chart]')).toHaveLength(4)
  const paths = vi.mocked(ledgerRequest).mock.calls.map(([path]) => new URLSearchParams(path.split('?')[1]))
  expect(paths).toHaveLength(4)
  expect(paths[0]?.get('year')).toBe(new URLSearchParams(query).get('year'))
  expect(paths[0]?.get('month')).toBe(new URLSearchParams(query).get('month'))
})
it.each([false, true])('keeps all charts visible for a month without fields (dark=%s)', async dark => {
  state.empty = true
  await mount(dark)
  expect(host.textContent).not.toContain('暂无能源数据')
  expect(host.querySelectorAll('button[aria-pressed]')).toHaveLength(9)
  expect(host.querySelectorAll('[data-chart]')).toHaveLength(4)
  expect([...host.querySelectorAll('[data-chart]')].every(chart => chart.getAttribute('data-theme') === (dark ? 'dark' : 'light'))).toBe(true)
  expect(host.querySelector('[aria-pressed="true"]')?.textContent).toContain('—')
  expect(host.textContent).toContain('已统计 0 天')
  expect(JSON.parse(host.querySelector('[data-chart=line]')?.getAttribute('data-values') ?? '[]')).toEqual(Array(31).fill(null))
  expect(JSON.parse(host.querySelector('[data-chart=pie]')?.getAttribute('data-values') ?? 'null')).toEqual([])
  expect(JSON.parse(host.querySelector('[data-series="电量月累计"]')?.getAttribute('data-values') ?? '[]')).toEqual(Array(4).fill(null))
  expect(JSON.parse(host.querySelector('[data-series="有效天数"]')?.getAttribute('data-values') ?? '[]')).toEqual(Array(9).fill(0))
})

it('keeps prior month figures when only the selected month is empty', async () => {
  state.emptyMonth = '7'
  await mount()
  expect(JSON.parse(host.querySelector('[data-series="电量月累计"]')?.getAttribute('data-values') ?? '[]')).toEqual([435, 465, 435, null])
})
it('refreshes calculations after readings change', async () => {
  await mount()
  expect(JSON.parse(host.querySelector('[data-chart=line]')!.getAttribute('data-values')!)[0]).toBe(0)
  state.delta = 50
  const refresh = [...host.querySelectorAll('button')].find(button => button.textContent?.replaceAll(' ', '') === '刷新')!
  await act(async () => refresh.click()); await settle(); await settle()
  expect(JSON.parse(host.querySelector('[data-chart=line]')!.getAttribute('data-values')!)[0]).toBe(50)
})
it('updates chart appearance immediately when appearance switches', async () => {
  await mount(); await render(true)
  expect([...host.querySelectorAll('[data-chart]')].every(chart => chart.getAttribute('data-theme') === 'dark')).toBe(true)
  await render(false)
  expect([...host.querySelectorAll('[data-chart]')].every(chart => chart.getAttribute('data-theme') === 'light')).toBe(true)
})
it('keeps available months while a failed history stays blank and can be refreshed', async () => {
  state.failure = '5'; await mount()
  expect(host.textContent).not.toContain('部分月份原表暂不可用')
  expect(host.querySelector('[data-platform-notice]')).toBeNull()
  expect(host.textContent).toContain('电量每日趋势')
  expect(JSON.parse(host.querySelector('[data-chart=bar]')!.getAttribute('data-values')!)[1]).toBeNull()
  state.failure = ''
  const refresh = [...host.querySelectorAll('button')].find(button => button.textContent?.replaceAll(' ', '') === '刷新')
  await act(async () => refresh?.click()); await settle(); await settle()
  expect(JSON.parse(host.querySelector('[data-chart=bar]')!.getAttribute('data-values')!)[1]).toBe(465)
})
it('shows the selected month access error within the overview without a banner', async () => {
  state.failure = '7'; await mount()
  expect(host.querySelector('[aria-label="月度能源概览"]')?.textContent).toContain('无权查看当前表')
  expect(host.querySelector('[data-platform-notice]')).toBeNull()
  expect(host.querySelector('[data-chart]')).toBeNull()
})
it('shows loading without invented totals and prioritizes the selected month', async () => {
  state.pending = true; await mount()
  expect(host.querySelector('.ant-skeleton')).not.toBeNull()
  expect(host.querySelector('[data-chart]')).toBeNull()
  expect(vi.mocked(ledgerRequest).mock.calls.map(([path]) => new URLSearchParams(path.split('?')[1]).get('month'))).toEqual(['7'])
})
it('keeps source errors out of the trend, monthly totals and coverage', async () => {
  state.gap = true; await mount()
  expect(host.textContent).not.toContain('月累计和日均暂不可用')
  expect(JSON.parse(host.querySelector('[data-chart=bar]')!.getAttribute('data-values')!)[3]).toBe(464)
  expect(host.querySelector('.ant-statistic-content')?.textContent).toContain('15.47')
  expect(JSON.parse(host.querySelector('[data-chart=line]')?.getAttribute('data-values') ?? '[]')[1]).toBeNull()
  expect(JSON.parse(host.querySelector('[data-series="有效天数"]')?.getAttribute('data-values') ?? '[]')[4]).toBe(30)
})
it.each([false, true])('omits imported month-end negatives from charts and statistics (dark=%s)', async dark => {
  state.importedNegatives = true
  await mount(dark)
  const iceWater = [...host.querySelectorAll<HTMLButtonElement>('button[aria-pressed]')].find(button => button.textContent?.includes('7℃冰水'))!
  await act(async () => iceWater.click())

  expect(iceWater.textContent).toContain('406月累计 · 29/31 天')
  expect(host.textContent).toContain('已统计 29 天')
  expect(host.textContent).toContain('未计入 30–31 日')
  expect([...host.querySelectorAll('.ant-statistic-content')].map(item => item.textContent)).toEqual(['14', '28'])
  expect(JSON.parse(host.querySelector('[data-chart=line]')?.getAttribute('data-values') ?? '[]')).toEqual([
    ...Array.from({ length: 29 }, (_, day) => day), null, null,
  ])
  expect(JSON.parse(host.querySelector('[data-series="有效天数"]')?.getAttribute('data-values') ?? '[]')[7]).toBe(29)
  expect(JSON.parse(host.querySelector('[data-chart=bar]')?.getAttribute('data-values') ?? '[]')).toEqual([378, 406, 378, 406])

  const average = [...host.querySelectorAll<HTMLElement>('.ant-segmented-item')].find(item => item.textContent === '日均')!
  await act(async () => average.click())
  expect(JSON.parse(host.querySelector('[data-chart=bar]')?.getAttribute('data-values') ?? '[]')).toEqual([13.5, 14, 13.5, 14])
})
it('switches the monthly comparison to daily averages to account for month length', async () => {
  await mount()
  const average = [...host.querySelectorAll<HTMLElement>('.ant-segmented-item')].find(item => item.textContent === '日均')!
  await act(async () => average.click())
  expect(host.querySelector('[data-chart=bar]')!.getAttribute('data-series')).toBe('电量日均')
  expect(JSON.parse(host.querySelector('[data-chart=bar]')!.getAttribute('data-values')!)).toEqual([14.5, 15, 14.5, 15])
})

async function selectMonth(month: number) {
  const input = host.querySelector<HTMLInputElement>('[aria-label="月份"]')
  if (!input) throw new Error('月份控件不存在')
  await act(async () => input.dispatchEvent(new MouseEvent('mousedown', { bubbles: true })))
  await settle()
  const option = document.querySelector<HTMLElement>(`.ant-select-item-option[title="${month}月"]`)
  if (!option) throw new Error(`月份选项不存在：${month}`)
  await act(async () => option.click())
  await settle()
}
it.each([false, true])('switches data immediately on month and year selection, retaining metric and comparison (dark=%s)', async dark => {
  await mount(dark)
  expect([...host.querySelectorAll('button')].some(button => button.textContent?.replaceAll(' ', '') === '查询')).toBe(false)
  const water = [...host.querySelectorAll<HTMLButtonElement>('button[aria-pressed]')].find(button => button.textContent?.includes('饮用水'))
  if (!water) throw new Error('饮用水指标不存在')
  await act(async () => water.click())
  const average = [...host.querySelectorAll<HTMLElement>('.ant-segmented-item')].find(item => item.textContent === '日均')
  if (!average) throw new Error('日均口径不存在')
  await act(async () => average.click())
  await selectMonth(9)
  expect(host.textContent).toContain('9 月能源概览')
  expect(window.location.search).toBe('?year=2026&month=9')
  expect(water.getAttribute('aria-pressed')).toBe('true')
  expect(host.querySelector('[data-chart=bar]')?.getAttribute('data-series')).toBe('饮用水日均')
  expect(JSON.parse(host.querySelector('[data-chart=line]')?.getAttribute('data-values') ?? '[]')).toHaveLength(30)
  const year = host.querySelector<HTMLInputElement>('[aria-label="年份"]')
  if (!year) throw new Error('年份控件不存在')
  await act(async () => year.dispatchEvent(new MouseEvent('mousedown', { bubbles: true })))
  await settle()
  await act(async () => year.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', keyCode: 38, bubbles: true })))
  await act(async () => year.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', keyCode: 13, bubbles: true })))
  await settle()
  expect(window.location.search).toBe('?year=2025&month=9')
  expect(vi.mocked(ledgerRequest).mock.calls.some(([path]) => path.includes('year=2025&month=9'))).toBe(true)
  expect(water.getAttribute('aria-pressed')).toBe('true')
})
it('allows another month to load while an earlier month is still pending', async () => {
  state.pending = true
  await mount()
  state.pending = false
  await selectMonth(9)
  expect(host.textContent).toContain('9 月能源概览')
  expect(host.textContent).toContain('已统计 30 天')
  expect(host.querySelector('[data-chart=line]')).not.toBeNull()
})

it('keeps chart layouts when configured fields have no valid readings', async () => {
  state.noReadings = true
  await mount()
  expect(host.querySelectorAll('[data-chart]')).toHaveLength(4)
  expect(host.querySelector('[aria-pressed="true"]')?.textContent).toContain('—')
  expect(host.textContent).not.toMatch(/本月暂无有效日数据|暂无可对比的蒸汽来源用量|暂无月度对比数据/)
  expect(JSON.parse(host.querySelector('[data-chart=line]')?.getAttribute('data-values') ?? '[]')).toEqual(Array(31).fill(null))
  expect(JSON.parse(host.querySelector('[data-series="有效天数"]')?.getAttribute('data-values') ?? '[]')).toEqual(Array(9).fill(0))
})

it.each([false, true])('updates cumulative usage, daily averages and comparisons as daily entries arrive (dark=%s)', async dark => {
  state.filledDays = 28
  await mount(dark)
  expect(host.querySelector('[data-platform-notice="warning"]')).toBeNull()
  expect(host.textContent).not.toContain('暂不可用')
  expect(host.textContent).toContain('已统计 28 天')
  expect(host.querySelector('.ant-statistic-content')?.textContent).toContain('13.5')
  expect(JSON.parse(host.querySelector('[data-chart=bar]')!.getAttribute('data-values')!)).toEqual([378, 378, 378, 378])
  const average = [...host.querySelectorAll<HTMLElement>('.ant-segmented-item')].find(item => item.textContent === '日均')!
  await act(async () => average.click())
  expect(JSON.parse(host.querySelector('[data-chart=bar]')!.getAttribute('data-values')!)).toEqual([13.5, 13.5, 13.5, 13.5])
  state.filledDays = 29
  const refresh = [...host.querySelectorAll('button')].find(button => button.textContent?.replaceAll(' ', '') === '刷新')!
  await act(async () => refresh.click()); await settle(); await settle()
  expect(host.textContent).toContain('已统计 29 天')
  expect(host.querySelector('[aria-pressed="true"]')?.textContent).toContain('406')
  expect(JSON.parse(host.querySelector('[data-chart=bar]')!.getAttribute('data-values')!)).toEqual([14, 14, 14, 14])
})

async function chooseSegment(label: string) {
  const option = [...host.querySelectorAll<HTMLElement>('.ant-segmented-item')].find(item => item.textContent === label)
  if (!option) throw new Error(`找不到选项 ${label}`)
  await act(async () => option.click())
  await settle()
}

function chartData(selector: string) {
  return JSON.parse(host.querySelector(selector)?.getAttribute('data-values') ?? 'null')
}

it.each([false, true])('shows annual cards, trends, monthly shares and coverage without a table (dark=%s)', async dark => {
  state.query = 'year=2028&month=2'
  state.emptyMonth = '3'
  state.gap = true
  await mount(dark)
  await chooseSegment('年度概览')
  expect(host.querySelector('table, [aria-label="月份"]')).toBeNull()
  expect(host.textContent).toContain('2028 年能源概览')
  expect(host.querySelectorAll('button[aria-pressed]')).toHaveLength(9)
  expect(host.querySelector('[aria-pressed="true"]')?.textContent).toContain('4,935年累计 · kWh · 334 天')
  expect(host.textContent).toContain('10%外供占比 · 335 天')
  expect(host.textContent).toContain('最高月累计 · 1月')
  expect([...host.querySelectorAll('[data-chart]')].every(chart => chart.getAttribute('data-theme') === (dark ? 'dark' : 'light'))).toBe(true)
  const paths = vi.mocked(ledgerRequest).mock.calls.map(([path]) => new URLSearchParams(path.split('?')[1]))
  expect(paths.filter(p => p.get('year') === '2028').map(p => Number(p.get('month'))).sort((a,b) => a-b))
    .toEqual(Array.from({ length: 12 }, (_, i) => i + 1))
  expect(chartData('[data-series="电量月累计"]')).toEqual([465,406,null,435,465,435,464,465,435,465,435,465])
  expect(chartData('[data-chart=pie]')).toHaveLength(11)
  expect(chartData('[data-chart=bar]')).toEqual([31,29,0,30,31,30,30,31,30,31,30,31])
  expect(host.querySelector('[aria-label="2月，有效 29 天，全月 29 天"]')).not.toBeNull()
  expect(host.querySelector('[aria-label="3月，有效 0 天，全月 31 天"]')).not.toBeNull()
  expect(host.querySelector('[aria-label="7月，有效 30 天，全月 31 天"]')).not.toBeNull()
  expect(host.querySelector('[aria-label="9月，有效 30 天，全月 30 天"]')).not.toBeNull()
  expect(host.textContent).toContain('全年 366 天')
  await chooseSegment('日均')
  expect(chartData('[data-series="电量日均"]')[6]).toBe(15.47)
  const share = [...host.querySelectorAll<HTMLButtonElement>('button[aria-pressed]')].find(button => button.textContent?.includes('外供蒸汽占比'))!
  await act(async () => share.click())
  expect(chartData('[data-chart=line]')[0]).toBe(10)
  expect(host.querySelector('[data-chart=pie]')).toBeNull()
  const september = [...host.querySelectorAll('button')].find(button => button.textContent === '9月')!
  await act(async () => september.click())
  await settle()
  expect(host.textContent).toContain('9 月能源概览')
  expect(host.textContent).toContain('外供蒸汽占比每日趋势')
  expect(window.location.search).toBe('?year=2028&month=9')
})

it('keeps zero values, distinguishes denied months and retries on refresh', async () => {
  state.failure = '1'
  state.filledDays = 1
  await mount()
  await chooseSegment('年度概览')
  expect(host.textContent).toContain('1月 · 无权查看当前表')
  expect(host.querySelector('[aria-label="1月，加载失败，全月 31 天"]')).not.toBeNull()
  expect(host.querySelector('[aria-pressed=true]')?.textContent).toContain('0小计 · kWh · 11 天')
  expect(chartData('[data-chart=line]').slice(0,2)).toEqual([null, 0])
  state.failure = ''
  const refresh = [...host.querySelectorAll('button')].find(button => button.textContent?.replaceAll(' ', '') === '刷新')!
  await act(async () => refresh.click())
  await settle()
  expect(host.querySelector('[aria-pressed=true]')?.textContent).toContain('0年累计 · kWh · 12 天')
})

it('shows loading without fabricated annual totals', async () => {
  state.pending = true
  await mount()
  await chooseSegment('年度概览')
  expect(host.querySelector('.ant-skeleton')).not.toBeNull()
  expect(host.querySelector('[data-chart]')).toBeNull()
  expect(vi.mocked(ledgerRequest).mock.calls).toHaveLength(4)
  await act(async () => window.history.replaceState(null, '', '/energy?year=2025&month=7'))
  await settle()
  expect(vi.mocked(ledgerRequest).mock.calls.slice(1).every(([, init]) => init?.signal?.aborted)).toBe(true)
})

it('shows missing data separately from zero usage for an empty year', async () => {
  state.empty = true
  await mount()
  await chooseSegment('年度概览')
  expect(host.textContent).toContain('电量暂无有效数据')
  expect(host.querySelector('[data-chart=line]')).toBeNull()
  expect(chartData('[data-chart=bar]')).toEqual(Array(12).fill(0))
})

it('uses the selected year and pools imported steam quantities', async () => {
  state.importedNegatives = true
  await mount()
  await chooseSegment('年度概览')
  expect(host.textContent).toContain('10%外供占比 · 365 天')
  await act(async () => window.history.replaceState(null, '', '/energy?year=2028&month=7'))
  await settle()
  expect(host.textContent).toContain('2028 年能源概览')
  expect(host.textContent).toContain('10%外供占比 · 366 天')
  expect(host.textContent).toContain('342 天')
})

it.each([false, true])('includes June in one annual total and weights steam by volume (dark=%s)', async dark => {
  state.mixed = true
  await mount(dark)
  await chooseSegment('年度概览')
  expect(host.textContent).not.toMatch(/待确认|原表/)
  expect(host.textContent).toContain('34,350年累计 · m³ · 365 天')
  const card = host.querySelector('[aria-pressed=true]')
  expect(card?.textContent).toBe('电量5,373年累计 · kWh · 365 天')
  expect(host.querySelectorAll('[data-chart=line]')).toHaveLength(1)
  expect(host.querySelectorAll('[data-chart=pie]')).toHaveLength(1)
  expect(chartData('[data-chart=line]')[5]).toBe(435)
  expect(chartData('[data-chart=pie]')).toHaveLength(12)
  const share = [...host.querySelectorAll<HTMLButtonElement>('button[aria-pressed]')].find(button => button.textContent?.includes('外供蒸汽占比'))!
  await act(async () => share.click())
  expect(share.textContent).toBe('外供蒸汽占比13.04%外供占比 · 365 天')
  expect(chartData('[data-series="外供蒸汽占比月占比"]')[5]).toBe(30)
  expect(host.querySelectorAll('[data-chart=line]')).toHaveLength(1)
  const june = [...host.querySelectorAll('button')].find(button => button.textContent === '6月')!
  await act(async () => june.click())
  await settle()
  expect(host.textContent).toContain('6 月能源概览')
  expect(host.querySelector('[aria-pressed=true]')?.textContent).toContain('30%月占比')
  expect(chartData('[data-chart=line]')[0]).toBe(30)
  expect(chartData('[data-chart=bar]')).toEqual([10, 10, 10, 30])
})

it.each([[2026, 28], [2028, 29]])('distinguishes valid readings from the length of February in %i', async (year, days) => {
  state.query = `year=${year}&month=2`
  state.filledDays = 27
  await mount()
  expect(host.textContent).toContain(`全月 ${days} 天`)
  expect(host.querySelector('[aria-pressed=true]')?.textContent).toContain(`27/${days} 天`)
  expect(chartData('[data-chart=line]')).toHaveLength(days)
  await chooseSegment('年度概览')
  expect(host.querySelector(`[aria-label="2月，有效 27 天，全月 ${days} 天"]`)).not.toBeNull()
})
