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

it('opens a compound LV batch from its child and preserves the child measurement', async () => {
  const parent = document.createElement('div')
  const root = createRoot(parent)
  getLvWorkbookSnapshot.mockResolvedValue({ code: 200, data: { rows: [] } })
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
    expect(batchRow?.textContent).toMatch(/5\s*\/\s*12/)
    await act(async () => { batchRow?.querySelector('button')?.click() })
    const detail = document.querySelector('[role="dialog"]')
    expect(detail?.textContent).toContain('发酵实绩')
    expect([...detail?.querySelectorAll('[role="tab"]') ?? []].map(tab => tab.textContent))
      .toEqual(['基础数据', '基础料统计', '灭菌降温统计', '过程记录'])
    expect(detail?.textContent).toContain('排产档案履历')
    expect(detail?.textContent).toContain('飞书基础数据')
    expect(detail?.textContent).toContain('总产量（原表值）')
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
    await act(async () => { source?.click() })
    const modal = [...document.querySelectorAll('[role="dialog"]')].find(panel => panel.textContent?.includes('LV 发酵数据来源'))
    expect(modal?.textContent).toContain('飞书原表链接')
    expect(modal?.textContent).toContain('同步日志')
    expect(modal?.querySelector('button[type="submit"]')?.textContent?.replace(/\s/g, '')).toBe('同步')
  } finally {
    act(() => root.unmount())
    parent.remove()
    useAuthStore.setState({ user: previousUser })
  }
})
