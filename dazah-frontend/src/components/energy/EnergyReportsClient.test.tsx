/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { App, ConfigProvider, theme } from 'antd'
import { afterEach, expect, it, vi } from 'vitest'
import type { WorkbookDataset } from '@/lib/api/energy-ledger'

const state = vi.hoisted((): { error?: Error; search?: string; datasets?: WorkbookDataset[]; queries: string[][] } => ({ queries: [] }))

vi.mock('next/navigation', () => ({
  usePathname: () => '/energy/reports',
  useSearchParams: () => new URLSearchParams(state.search ?? 'year=2026&month=7&dataset=饮用水码'),
}))
vi.mock('@tanstack/react-query', () => ({ useQuery: ({ queryKey }: { queryKey: string[] }) => { state.queries.push(queryKey); return { data: state.datasets, error: state.error, isFetching: false } } }))
vi.mock('./EnergyWorkbookClient', () => ({ EnergyWorkbookClient: ({ dataset }: { dataset: string }) => <div>原表结果 · {dataset}</div> }))

import { EnergyReportsClient } from './EnergyReportsClient'

afterEach(() => { state.error = undefined; state.search = undefined; state.datasets = undefined; state.queries = []; document.body.innerHTML = ''; window.history.replaceState(null, '', '/') })

it.each([false, true])('exposes all 21 worksheet links and switches with the queried month (dark=%s)', async dark => {
  const names = ['饮用水码', '冰水码', '蒸汽码', '循环水码', '空气码', '电量', '饮用水量', '蒸汽量', '冰水量', '空气量', '循环水量', '日用量', '101车间', '102-1车间', '103-1车间', '103-2车间', '201-1车间', '201-2车间', '203-1车间', '203-2车间', '203-3车间']
  state.datasets = names.map(name => ({ name, kind: name.endsWith('码') ? 'reading' : name === '电量' ? 'mixed' : 'usage' }))
  const node = document.createElement('div'); document.body.append(node)
  const root = createRoot(node)
  await act(async () => root.render(<ConfigProvider theme={{ algorithm: dark ? theme.darkAlgorithm : theme.defaultAlgorithm }}><App><EnergyReportsClient /></App></ConfigProvider>))
  const sheets = node.querySelector('nav[aria-label="报表工作表"]')!
  const links = Array.from(sheets.querySelectorAll('a'))
  expect(links.map(link => link.textContent)).toEqual(['日用量', ...names.filter(name => name !== '日用量')])
  expect(Array.from(sheets.querySelectorAll('h4')).map(heading => heading.firstChild?.textContent)).toEqual(['汇总报表', '计量读数', '用量明细', '车间报表'])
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

it.each([false, true])('applies and resets client report filters without server navigation (dark=%s)', async dark => {
  const node = document.createElement('div'); document.body.append(node)
  const root = createRoot(node)
  await act(async () => root.render(<ConfigProvider theme={{ algorithm: dark ? theme.darkAlgorithm : theme.defaultAlgorithm }}><App><EnergyReportsClient /></App></ConfigProvider>))
  const labels = Array.from(node.querySelectorAll('label'))
  expect(labels.map(label => label.firstChild?.textContent?.trim())).toEqual(['年份', '月份'])
  expect(labels[0].querySelector('[aria-label="年份"]')).not.toBeNull()
  expect(labels[1].querySelector('[aria-label="月份"]')).not.toBeNull()
  const button = (label: string) => Array.from(node.querySelectorAll('button')).find(item => item.textContent?.replaceAll(' ', '') === label)
  await act(async () => button('查询')?.click())
  const params = new URLSearchParams(window.location.search)
  expect(params.get('dataset')).toBe('饮用水码')
  expect(params.get('year')).toBe('2026')
  expect(params.get('month')).toBe('7')
  expect(params.has('report_scope')).toBe(false)
  expect(params.has('page')).toBe(false)
  expect(node.textContent).toContain('原表结果')
  await act(async () => button('重置')?.click())
  expect(window.location.pathname).toBe('/energy/reports')
  expect(window.location.search).toBe('')
  await act(async () => root.unmount())
})

it.each(['year=2026&month=7&report_scope=plant', 'year=2026&month=7&dataset=&report_scope=detail', 'year=2026&month=7&dataset=日总量'])('uses the daily usage worksheet for legacy aggregate links (%s)', async search => {
  state.search = search
  const node = document.createElement('div'); document.body.append(node)
  const root = createRoot(node)
  await act(async () => root.render(<App><EnergyReportsClient /></App>))
  expect(node.textContent).toContain('原表结果 · 日用量')
  expect(node.textContent).not.toContain('按统计范围汇总')
  expect(node.querySelector('[aria-label="统计范围"]')).toBeNull()
  expect(node.querySelector('[aria-label="能源类别"]')).toBeNull()
  expect(node.querySelector('[aria-label="车间"]')).toBeNull()
  const query = Array.from(node.querySelectorAll('button')).find(button => button.textContent?.replaceAll(' ', '') === '查询')
  await act(async () => query?.click())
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
  expect(state.queries).toEqual([['energy-ledger', 'datasets']])
  await act(async () => root.unmount())
})
