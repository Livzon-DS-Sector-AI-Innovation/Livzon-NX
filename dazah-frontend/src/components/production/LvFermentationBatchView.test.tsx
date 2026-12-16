/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { ConfigProvider, theme } from 'antd'
import type { EChartsOption } from 'echarts'
import { expect, it, vi } from 'vitest'
import { useAuthStore } from '@/stores/auth'
import LvFermentationBatchView from './LvFermentationBatchView'

const actions = vi.hoisted(() => ({ getStatinFermentationDetails: vi.fn(), getLvWorkbookSnapshot: vi.fn(), syncLvWorkbook: vi.fn() }))
vi.mock('@/actions/production', () => actions)
vi.mock('@/components/shared/ThemedSeriesChart', () => ({
  default: ({ option }: { option: EChartsOption }) => {
    const series = Array.isArray(option.series) ? option.series[0] : option.series
    return <div role="img" aria-label={option.aria?.label?.description}
      data-points={JSON.stringify(series && 'data' in series ? series.data : undefined)} />
  },
}))
const { getStatinFermentationDetails, getLvWorkbookSnapshot } = actions

it('uses kg from a unique matching LV summary only when registered yield is missing', async () => {
  const parent = document.createElement('div')
  const root = createRoot(parent)
  const cases = [
    { batch: 'LV-26053', tank: '301B', raw: '133000', expected: '133000' },
    { batch: 'LV-26054', tank: '301B', raw: '5.1', registered: 0, expected: '0' },
    { batch: 'LV-26055', tank: '302B', raw: '123', expected: '—' },
    { batch: 'LV-26056', tank: '301B', raw: '123', duplicate: true, expected: '—' },
    { batch: 'LV-26057', tank: '301B', raw: '1,20', expected: '—' },
    { batch: 'LV-26058', tank: '301B', raw: '0', expected: '0' },
    { batch: 'LV-26059', tank: '', raw: '10', expected: '—' },
    { batch: 'LV-26060', tank: '301B', raw: ' 12.75 ', expected: '12.75' },
  ]
  getStatinFermentationDetails.mockResolvedValue({ code: 200, data: {
    batches: cases.map(({ batch, registered }) => ({
      batch_no: batch, members: [{ batch_no: batch, fermenter: '301B' }],
      actual: { yield_kg: registered ?? null },
    })),
  } })
  getLvWorkbookSnapshot.mockResolvedValue({ code: 200, data: {
    rows: cases.flatMap(({ batch, tank, raw, duplicate }, i) => {
      const summary = { batch, section: 'summary', row: i + 5, values: { V: tank, BB: raw } }
      return duplicate ? [summary, { ...summary, row: 30 }] : [summary]
    }),
  } })
  try {
    await act(async () => { root.render(<LvFermentationBatchView />) })
    const headers = [...parent.querySelectorAll('thead th')]
    const column = headers.findIndex(header => header.textContent === '实际罐产（kg）')
    for (const { batch, expected } of cases) {
      const row = [...parent.querySelectorAll('tbody tr')].find(item => item.textContent?.includes(batch))
      expect(row?.querySelectorAll('td')[column]?.textContent, batch).toBe(expected)
    }
  } finally {
    act(() => root.unmount())
  }
})

it('shows the selected child with its own process readings, equipment and yield', async () => {
  const root = createRoot(document.createElement('div'))
  getLvWorkbookSnapshot.mockResolvedValue({ code: 200, data: {
    sheets: [{ section: 'ph', url: 'https://example.test/sheets/demo', headers: [{}, { G: '接后', H: '2h' }] }],
    rows: [
      { batch: 'LV-26052', row: 5, section: 'summary', values: { V: '306B', BB: '100' } },
      { batch: 'LV-26053', row: 6, section: 'summary', values: { V: '301B', BB: '88.4' } },
      { batch: 'LV-26053', row: 7, section: 'ph', values: { G: '7.1', H: '7.2' } },
    ],
  } })
  getStatinFermentationDetails.mockResolvedValue({ code: 200, data: { batches: [{
    batch_no: 'LV-26052/053', actual: null,
    members: [{ batch_no: 'LV-26052', fermenter: '306B' }, { batch_no: 'LV-26053', fermenter: '301B' }],
  }] } })
  try {
    await act(async () => { root.render(<LvFermentationBatchView requestedBatch="LV-26053" openComparison />) })
    const table = document.querySelector('[role="dialog"] tbody')
    expect(table?.textContent).toContain('2 个测点')
    expect(table?.textContent).toContain('301B')
    expect(table?.textContent).toContain('88.4')
    expect(table?.textContent).not.toContain('306B')
  } finally {
    act(() => root.unmount())
  }
})

it('opens a compound LV batch from its child and preserves the child measurement', async () => {
  const parent = document.createElement('div')
  const root = createRoot(parent)
  getLvWorkbookSnapshot.mockResolvedValue({ code: 200, data: { rows: [
    { batch: 'LV-26052', row: 5, section: 'summary', values: { V: '306B', BB: '133,000' } },
    { batch: 'LV-26053', row: 6, section: 'summary', values: { V: '301B', BB: '100' } },
  ] } })
  getStatinFermentationDetails.mockResolvedValue({ code: 200, data: { batches: [{
    batch_no: 'LV-26052/053',
    actual: null,
    members: [{ batch_no: 'LV-26052', fermenter: '306B' }, {
      batch_no: 'LV-26053', fermenter: '301B',
      actual: { dump_date: '2026-09-20', yield_kg: 88.4 },
    }],
  }] } })
  try {
    await act(async () => { root.render(<LvFermentationBatchView requestedBatch="LV-26053" />) })
    expect(getStatinFermentationDetails).toHaveBeenCalledWith('LV')
    expect(parent.querySelector('tbody')?.textContent).toContain('见子批')
    const drawer = document.querySelector('[role="dialog"]')
    expect(drawer?.textContent).toContain('洛伐他汀发酵详情 · LV-26052/053')
    const child = Array.from(drawer?.querySelectorAll('tbody tr') ?? [])
      .find(row => row.textContent?.includes('LV-26053'))
    expect(child?.textContent).toContain('2026-09-20')
    expect(child?.textContent).toContain('88.4')
    const sibling = Array.from(drawer?.querySelectorAll('tbody tr') ?? [])
      .find(row => row.textContent?.includes('LV-26052'))
    expect(sibling?.textContent).toContain('133000')
    expect(drawer?.querySelector('.ant-descriptions')?.textContent).not.toContain('133000')
  } finally {
    act(() => root.unmount())
  }
})

it.each([
  ['light', theme.defaultAlgorithm],
  ['dark', theme.darkAlgorithm],
] as const)('aligns the LV layout and preserves source values in %s mode', async (_, algorithm) => {
  const parent = document.createElement('div')
  document.body.append(parent)
  const root = createRoot(parent)
  const previousUser = useAuthStore.getState().user
  useAuthStore.setState({ user: { id: 'test-lv-user', name: '测试', role: 'admin' } })
  getStatinFermentationDetails.mockResolvedValue({ code: 200, data: { batches: [
    { batch_no: 'LV-99701', members: [{ batch_no: 'LV-99701', fermenter: '301B' }], actual: null },
    { batch_no: 'LV-99702', members: [{ batch_no: 'LV-99702', fermenter: '304B' }], actual: null },
  ] } })
  const url = 'https://example.feishu.cn/sheets/sample'
  getLvWorkbookSnapshot.mockResolvedValue({ code: 200, data: {
    url,
    version: 'latest', versions: [{ version: 'latest', synced_at: '2026-08-18T00:00:00Z' }],
    sheets: [
      { section: 'summary', title: '基础数据', url, headers: [] },
      { section: 'materials', title: '基础料统计', url, headers: [{ C: '种子罐' }, { C: '生产用料' }, { C: '棉籽蛋白' }] },
      { section: 'sterilization', title: '灭菌降温统计', url, headers: [{ E: '种子灭菌降温统计' }, { E: '开始灭菌' }] },
      { section: 'ph', title: 'pH', url, headers: [{ C: '种子罐', H: '发酵罐' }, { C: 'pH', H: 'pH' }, { I: '13hr' }] },
      { section: 'sugarFeed', title: '补糖量', url, headers: [{}, { C: '开始补糖' }, { D: '补糖量L', E: '36hr', R: '总补糖量L' }] },
    ],
    rows: [
      { batch: 'LV-99701', row: 5, section: 'summary', values: { V: '301B', W: '2026-08-05', AR: '2026-08-16', BB: '99999' } },
      { batch: 'LV-99701', row: 4, section: 'materials', values: { C: '48.5' } },
      { batch: 'LV-99701', row: 3, section: 'sterilization', values: { E: '21:35' } },
      { batch: 'LV-99701', row: 4, section: 'ph', values: { I: '6.81' } },
      { batch: 'LV-99701', row: 4, section: 'sugarFeed', values: { C: '32hr', D: '20', E: '45', R: '65' } },
    ],
  } })
  try {
    await act(async () => {
      root.render(<ConfigProvider theme={{ algorithm }}><LvFermentationBatchView /></ConfigProvider>)
    })
    expect(parent.querySelector('[aria-label="实绩状态"]')).toBeTruthy()
    expect(parent.querySelector('[aria-label="数据状态"]')).toBeTruthy()
    expect(parent.textContent).toContain('LV-99702')
    const linked = [...parent.querySelectorAll('button')].find(button => button.textContent?.includes('已关联 1'))
    expect(linked).toBeDefined()
    await act(async () => { linked?.click() })
    expect(parent.textContent).not.toContain('LV-99702')
    const batchRow = [...parent.querySelectorAll('tbody tr')].find(row => row.textContent?.includes('LV-99701'))
    expect(batchRow?.textContent).toContain('2026-08-16')
    expect(batchRow?.textContent).toContain('99999')
    expect(batchRow?.textContent).toMatch(/5\s*\/\s*12/)
    await act(async () => { batchRow?.querySelector('button')?.click() })
    const detail = document.querySelector('[role="dialog"]')
    expect(detail?.textContent).toContain('发酵实绩')
    expect([...detail?.querySelectorAll('[role="tab"]') ?? []].map(tab => tab.textContent))
      .toEqual(['基础数据', '基础料统计', '灭菌降温统计', '过程记录'])
    expect(detail?.textContent).toContain('排产档案履历')
    expect(detail?.querySelector('a[href*="anomalies"]')?.getAttribute('href')).toContain('product=LV&batch=LV-99701')
    expect(detail?.textContent).toContain('飞书基础数据')
    expect(detail?.textContent).toContain('总产量（kg）')
    expect(detail?.querySelector('.ant-descriptions')?.textContent).toContain('99999')
    expect(detail?.textContent).toContain('2026-08-16')
    expect(detail?.textContent).toContain('99999')
    async function selectTab(name: string) {
      const tab = [...detail?.querySelectorAll<HTMLElement>('[role="tab"]') ?? []]
        .find(element => element.textContent === name)
      expect(tab).toBeDefined()
      await act(async () => { tab?.click() })
    }
    async function selectMetric(name: string) {
      const label = [...detail?.querySelectorAll('label') ?? []]
        .find(element => element.textContent?.trim() === name)
      expect(label).toBeDefined()
      await act(async () => { label?.click() })
    }
    await selectTab('基础料统计')
    expect(detail?.textContent).toContain('棉籽蛋白')
    expect(detail?.textContent).toContain('48.5')
    await selectTab('灭菌降温统计')
    expect(detail?.textContent).toContain('开始灭菌')
    expect(detail?.textContent).toContain('21:35')
    await selectTab('过程记录')
    await selectMetric('pH')
    const ph = detail?.querySelector('[aria-label="发酵罐 pH实测曲线"]')
    expect(ph?.getAttribute('data-points')).toBe('[6.81]')
    expect(detail?.querySelector('[aria-label="批次 pH实测曲线"]')).toBeNull()
    await selectMetric('补糖量')
    const sugar = detail?.querySelector('[aria-label="补糖量 补糖量实测曲线"]')
    expect(sugar?.getAttribute('data-points')).toBe('[20,45]')
    const source = [...parent.querySelectorAll('button')].find(button => button.textContent?.includes('LV 数据来源'))
    expect(source).toBeDefined()
    vi.stubGlobal('fetch', vi.fn(async () => Response.json({ code: 200, data: [{
      code: 'LV', name: '洛伐他汀', state: 'success', automatic: false, minutes: 10,
    }] })))
    await act(async () => { source?.click() })
    const modal = [...document.querySelectorAll('[role="dialog"]')].find(panel => panel.textContent?.includes('LV 发酵数据来源'))
    expect(modal?.textContent).toContain('飞书原表链接')
    expect(modal?.textContent).toContain('同步日志')
    expect(modal?.querySelector('[aria-label="洛伐他汀自动同步"]')?.getAttribute('aria-checked')).toBe('false')
    expect(modal?.querySelector('button[type="submit"]')?.textContent?.replace(/\s/g, '')).toBe('同步')
  } finally {
    act(() => root.unmount())
    vi.unstubAllGlobals()
    parent.remove()
    useAuthStore.setState({ user: previousUser })
  }
})

it('keeps a historical batch with only a process row in the comparison', async () => {
  const root = createRoot(document.createElement('div'))
  getStatinFermentationDetails.mockResolvedValue({ code: 200, data: { batches: [] } })
  getLvWorkbookSnapshot.mockResolvedValue({ code: 200, data: {
    rows: [{ section: 'ph', batch: 'LV-99703', row: 5, values: { H: '6.78', I: '6.79' } }],
    sheets: [{ section: 'ph', title: 'pH', url: 'https://example.test/sheets/demo?sheet=a', headers: [{}, { H: '13hr', I: '16hr' }] }],
  } })
  try {
    await act(async () => {
      root.render(<LvFermentationBatchView requestedBatch="LV-99703" openComparison />)
    })
    const row = document.querySelector('[role="dialog"] tr[data-row-key="LV-99703"]')
    expect(row?.textContent).toContain('2 个测点')
    expect(row?.textContent).toContain('13–16 h')
  } finally { act(() => root.unmount()) }
})
