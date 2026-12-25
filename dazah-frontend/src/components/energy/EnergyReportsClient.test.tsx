/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { App, ConfigProvider, theme } from 'antd'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { requestSidebarNavigation } from '@/lib/sidebar-navigation'
import type { WorkbookDataset } from '@/lib/api/energy-ledger'

const state = vi.hoisted((): { error?: Error; datasets?: WorkbookDataset[]; queries: string[][] } => ({ queries: [] }))
const actions = vi.hoisted(() => ({ canEdit: false, create: vi.fn(), setQueryData: vi.fn() }))

vi.mock('@/actions/energy-ledger', () => ({ createEnergyWorkbook: actions.create }))
vi.mock('@/stores/auth', () => ({ useAuthStore: (select: (auth: { hasPagePermission: () => boolean }) => boolean) => select({ hasPagePermission: () => actions.canEdit }) }))

vi.mock('next/navigation', () => ({
  usePathname: () => '/energy/reports',
  useSearchParams: () => new URLSearchParams(window.location.search),
}))
vi.mock('./EnergyPeriodSelect', () => ({
  EnergyPeriodSelect: ({ year, month, onYear, onMonth }: { year: number; month: number; onYear: (value: number) => void; onMonth: (value: number) => void }) => <>
    <label>年份<select aria-label="年份" value={year} onChange={event => onYear(Number(event.target.value))}>
      <option value="2026">2026年</option><option value="2025">2025年</option>
    </select></label>
    <label>月份<select aria-label="月份" value={month} onChange={event => onMonth(Number(event.target.value))}>
      <option value="7">7月</option><option value="8">8月</option>
    </select></label>
  </>,
}))
vi.mock('@tanstack/react-query', () => ({
  useQuery: ({ queryKey }: { queryKey: string[] }) => { state.queries.push(queryKey); return { data: state.datasets, error: state.error, isFetching: false } },
  useQueryClient: () => ({ cancelQueries: vi.fn(), invalidateQueries: vi.fn(), setQueryData: actions.setQueryData }),
}))
vi.mock('./EnergyWorkbookClient', () => ({ EnergyWorkbookClient: ({ dataset, onDirtyChange }: { dataset: string; onDirtyChange: (dirty: boolean) => void }) => <>
  <div>原表结果 · {dataset}</div>
  <button onClick={() => onDirtyChange(true)}>模拟未保存编辑</button>
</> }))

import { EnergyReportsClient } from './EnergyReportsClient'

beforeEach(() => window.history.replaceState(null, '', '/energy/reports?year=2026&month=7&dataset=饮用水码'))
afterEach(() => { state.error = undefined; state.datasets = undefined; state.queries = []; actions.canEdit = false; vi.clearAllMocks(); document.body.innerHTML = ''; window.history.replaceState(null, '', '/') })

async function selectPeriod(label: '年份' | '月份', value: string) {
  const select = document.querySelector<HTMLSelectElement>(`select[aria-label="${label}"]`)!
  await act(async () => {
    select.value = value
    select.dispatchEvent(new Event('change', { bubbles: true }))
  })
}

it.each([false, true])('exposes all 21 worksheet links and switches with the queried month (dark=%s)', async dark => {
  const names = ['饮用水码', '冰水码', '蒸汽码', '循环水码', '空气码', '电量', '饮用水量', '蒸汽量', '冰水量', '空气量', '循环水量', '日用量', '101车间', '102-1车间', '103-1车间', '103-2车间', '201-1车间', '201-2车间', '203-1车间', '203-2车间', '203-3车间']
  state.datasets = names.map(name => ({ name, kind: name.endsWith('码') ? 'reading' : name === '电量' ? 'mixed' : 'usage' }))
  const node = document.createElement('div'); document.body.append(node)
  const root = createRoot(node)
  await act(async () => root.render(<ConfigProvider theme={{ algorithm: dark ? theme.darkAlgorithm : theme.defaultAlgorithm }}><App><EnergyReportsClient /></App></ConfigProvider>))
  const sheets = node.querySelector('nav[aria-label="报表工作表"]')!
  const links = Array.from(sheets.querySelectorAll('a'))
  expect(links.map(link => link.textContent)).toEqual(['日用量', ...names.filter(name => name !== '日用量')])
  expect(Array.from(sheets.querySelectorAll('h4')).map(heading => heading.firstChild?.textContent)).toEqual(['汇总报表', '原表读数', '用量明细', '车间报表'])
  expect(Array.from(sheets.querySelectorAll('[aria-label="原表读数"] a'), link => link.textContent)).toEqual(names.slice(0, 6))
  expect(Array.from(sheets.querySelectorAll('[aria-label="用量明细"] a'), link => link.textContent)).toEqual(names.slice(6, 11))
  expect(sheets.querySelector('[aria-current="page"]')?.textContent).toBe('饮用水码')
  for (const link of links) {
    await act(async () => link.click())
    const params = new URLSearchParams(window.location.search)
    expect(params.get('dataset')).toBe(link.textContent)
    expect(params.get('year')).toBe('2026')
    expect(params.get('month')).toBe('7')
  }
  await act(async () => root.unmount())
})

it.each([false, true])('queries on year and month selection with the active worksheet, and keeps reset (dark=%s)', async dark => {
  const node = document.createElement('div'); document.body.append(node)
  const root = createRoot(node)
  const render = () => act(async () => root.render(<ConfigProvider theme={{ algorithm: dark ? theme.darkAlgorithm : theme.defaultAlgorithm }}><App><EnergyReportsClient /></App></ConfigProvider>))
  await render()
  const labels = Array.from(node.querySelectorAll('label'))
  expect(labels.map(label => label.firstChild?.textContent?.trim())).toEqual(['年份', '月份'])
  expect(labels[0].querySelector('[aria-label="年份"]')).not.toBeNull()
  expect(labels[1].querySelector('[aria-label="月份"]')).not.toBeNull()
  const button = (label: string) => Array.from(node.querySelectorAll('button')).find(item => item.textContent?.replaceAll(' ', '') === label)
  expect(button('查询')).toBeUndefined()
  await selectPeriod('年份', '2025')
  expect(new URLSearchParams(window.location.search).get('year')).toBe('2025')
  await render()
  expect(state.queries).toContainEqual(['energy-ledger', 'datasets', 'year=2025&month=7'])
  await selectPeriod('月份', '8')
  const params = new URLSearchParams(window.location.search)
  expect(params.get('dataset')).toBe('饮用水码')
  expect(params.get('year')).toBe('2025')
  expect(params.get('month')).toBe('8')
  expect(params.has('report_scope')).toBe(false)
  expect(params.has('page')).toBe(false)
  await render()
  expect(state.queries).toContainEqual(['energy-ledger', 'datasets', 'year=2025&month=8'])
  expect(node.textContent).toContain('原表结果')
  await act(async () => button('重置')?.click())
  expect(window.location.pathname).toBe('/energy/reports')
  expect(window.location.search).toBe('')
  await act(async () => root.unmount())
})

it.each(['year=2026&month=7&report_scope=plant', 'year=2026&month=7&dataset=&report_scope=detail', 'year=2026&month=7&dataset=日总量'])('uses the daily usage worksheet for legacy aggregate links (%s)', async search => {
  window.history.replaceState(null, '', `/energy/reports?${search}`)
  const node = document.createElement('div'); document.body.append(node)
  const root = createRoot(node)
  await act(async () => root.render(<App><EnergyReportsClient /></App>))
  expect(node.textContent).toContain('原表结果 · 日用量')
  expect(node.textContent).not.toContain('按统计范围汇总')
  expect(node.querySelector('[aria-label="统计范围"]')).toBeNull()
  expect(node.querySelector('[aria-label="能源类别"]')).toBeNull()
  expect(node.querySelector('[aria-label="车间"]')).toBeNull()
  await selectPeriod('月份', '8')
  expect(new URLSearchParams(window.location.search).get('dataset')).toBe('日用量')
  expect(new URLSearchParams(window.location.search).has('report_scope')).toBe(false)
  await act(async () => root.unmount())
})

it('queries the workbook catalog and displays its failure within the reports page', async () => {
  state.error = new Error('能源报表目录加载失败')
  const node = document.createElement('div')
  document.body.append(node)
  const root = createRoot(node)
  await act(async () => root.render(<App><EnergyReportsClient /></App>))
  expect(node.textContent).toContain('能源报表目录加载失败')
  expect(state.queries).toEqual([['energy-ledger', 'datasets', 'year=2026&month=7']])
  await act(async () => root.unmount())
})

it.each(['link', 'sidebar'])('asks before navigating with unsaved report edits through %s', async entry => {
  const host = document.createElement('div'); document.body.append(host)
  const root = createRoot(host)
  const navigate = vi.fn()
  const dashboard = document.createElement('a')
  dashboard.href = '/energy'
  dashboard.addEventListener('click', event => { event.preventDefault(); navigate() })
  document.body.append(dashboard)
  const button = (text: string) => [...document.querySelectorAll('button')].find(node => node.textContent?.replace(/\s/g, '') === text)
  try {
    await act(async () => root.render(<App><EnergyReportsClient /></App>))
    await act(async () => button('模拟未保存编辑')?.click())
    await act(async () => { if (entry === 'sidebar') requestSidebarNavigation(navigate); else dashboard.click() })
    expect(navigate).not.toHaveBeenCalled()
    expect(document.body.textContent).toContain('离开当前报表并放弃未保存的修改？')
    await act(async () => button('放弃修改并离开')?.click())
    expect(navigate).toHaveBeenCalledOnce()
  } finally { await act(async () => root.unmount()) }
})

it('widens the data area when the directory is collapsed and keeps a worksheet selector', async () => {
  state.datasets = [{ name: '饮用水码', kind: 'reading' }, { name: '蒸汽量', kind: 'usage' }]
  const node = document.createElement('div')
  document.body.append(node)
  const root = createRoot(node)
  await act(async () => root.render(<App><EnergyReportsClient /></App>))
  const toggle = () => node.querySelector<HTMLButtonElement>('[aria-controls="energy-report-directory"]')!
  expect(toggle().getAttribute('aria-expanded')).toBe('true')
  await act(async () => toggle().click())
  expect(toggle().getAttribute('aria-expanded')).toBe('false')
  expect(node.querySelector('nav[aria-label="报表工作表"]')).toBeNull()
  expect(node.querySelector('[role="combobox"][aria-label="选择报表"]')).not.toBeNull()
  expect(node.textContent).toContain('原表结果 · 饮用水码')
  await act(async () => toggle().click())
  expect(node.querySelectorAll('nav[aria-label="报表工作表"] a')).toHaveLength(2)
  await act(async () => root.unmount())
})

it('creates an empty worksheet in the displayed month and selects it', async () => {
  actions.canEdit = true
  actions.create.mockResolvedValue({ ok: true, data: { name: '月度修正', kind: 'mixed', custom: true } })
  const node = document.createElement('div'); document.body.append(node)
  const root = createRoot(node)
  try {
    await act(async () => root.render(<App><EnergyReportsClient /></App>))
    const button = (text: string) => Array.from(document.querySelectorAll('button')).find(item => item.textContent?.replace(/\s/g, '') === text)
    await act(async () => button('新增报表')?.click())
    const field = document.querySelector<HTMLInputElement>('[aria-label="报表名称"]')
    expect(field).not.toBeNull()
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(field, '月度修正')
      field?.dispatchEvent(new Event('input', { bubbles: true }))
    })
    await act(async () => button('创建')?.click())
    expect(actions.create).toHaveBeenCalledWith({ year: 2026, month: 7, name: '月度修正' })
    expect(new URLSearchParams(window.location.search).get('dataset')).toBe('月度修正')
    expect(actions.setQueryData).toHaveBeenCalledWith(['energy-ledger', 'datasets', 'year=2026&month=7'], expect.any(Function))
  } finally { await act(async () => root.unmount()) }
})
