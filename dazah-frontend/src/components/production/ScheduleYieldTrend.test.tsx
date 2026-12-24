/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { ScheduleDailyQueryParams } from '@/actions/production'
import type { ScheduleDailyOverview, ScheduleTrackingBatch } from '@/types/production'
import ScheduleYieldTrend from './ScheduleYieldTrend'

type TestOption = {
  legend?: unknown
  xAxis: { data: string[] }
  yAxis: {
    min: (extent: { min: number; max: number }) => number
    max: (extent: { min: number; max: number }) => number
  }
  series: {
    data: (number | null)[]
    smooth: number
    smoothMonotone: string
    tooltip: { valueFormatter(value: unknown, index: number): string }
  }[]
}
const chart = vi.hoisted(() => vi.fn<(props: { option: TestOption }) => null>(() => null))
const load = vi.hoisted(() => vi.fn())
vi.mock('@/components/shared/ThemedSeriesChart', () => ({ default: chart }))
vi.mock('@/actions/production', () => ({ getScheduleDailySummary: load }))

function batch(batch_no: string, dumped_at: string, yield_kg: number): ScheduleTrackingBatch {
  return { batch_no, dumped_at, yield_kg, members: [batch_no], inoculated_at: null,
    events: [], changes: [], missing: [], anomalies: [] }
}
function overview(...batches: ScheduleTrackingBatch[]): ScheduleDailyOverview {
  return { product_code: 'MC', date_from: '2023-01-01', date_to: '2026-12-31', batches, days: [],
    summary: { status_counts: {}, pending_days: 0, change_count: 0, anomaly_count: 0 } }
}
let root: Root
let host: HTMLElement
beforeEach(() => {
  load.mockReset()
  chart.mockClear()
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
})
const option = () => chart.mock.lastCall![0].option
async function render(data: ScheduleDailyOverview, query: ScheduleDailyQueryParams) {
  await act(async () => root.render(<ScheduleYieldTrend data={data} query={query} />))
}
async function clickCompare() {
  await act(async () => host.querySelector<HTMLButtonElement>('[role="switch"]')!.click())
}

it('首次缩窄立即重绘产量图，隐藏或切换主题时不再调整旧图', async () => {
  await render(overview(batch('FA-1', '2026-12-03', 100)), { product: 'FA' })
  const container = document.createElement('div')
  let width = 1560
  Object.defineProperty(container, 'clientWidth', { get: () => width })
  const instance = (initial: number) => ({
    getDom: () => container,
    getWidth: () => initial,
    isDisposed: vi.fn(() => false),
    resize: vi.fn(({ width }: { width: number }) => { initial = width }),
  })
  const ready = (chart.mock.lastCall![0] as unknown as {
    onChartReady: (value: ReturnType<typeof instance>) => void
  }).onChartReady
  const callbacks: (() => void)[] = []
  const disconnect = vi.fn()
  vi.stubGlobal('ResizeObserver', class {
    constructor(private callback: () => void) {}
    observe(element: Element) { if (element === container) callbacks.push(this.callback) }
    disconnect = disconnect
    unobserve() {}
  })
  try {
    const first = instance(width)
    act(() => ready(first))
    callbacks[0]()
    expect(first.resize).not.toHaveBeenCalled()
    width = 540
    callbacks[0]()
    expect(first.getWidth()).toBe(540)
    width = 0
    callbacks[0]()
    expect(first.resize).toHaveBeenCalledTimes(1)
    first.isDisposed.mockReturnValue(true)
    width = 1700
    callbacks[0]()
    expect(first.resize).toHaveBeenCalledTimes(1)
    const dark = instance(540)
    act(() => ready(dark))
    expect(disconnect).toHaveBeenCalled()
    expect(dark.getWidth()).toBe(1700)
    width = 1560
    callbacks[1]()
    expect(dark.getWidth()).toBe(1560)
  } finally {
    vi.unstubAllGlobals()
  }
})

it('counts a combined weight only once and excludes it from tank-specific totals', async () => {
  const data = overview(batch('LV-26052/053', '2026-09-20', 120), batch('LV-26052', '2026-09-20', 50), batch('LV-26053', '2026-09-20', 70))
  await render(data, { product: 'LV' })
  const sum = [...host.querySelectorAll('label')].find(e => e.textContent === '总产量')
  await act(async () => sum!.click())
  expect(option().series[0].data).toEqual([120])
  await render(data, { product: 'LV', ferment_tank_no: '301B' })
  expect(host.textContent).toContain('暂无已录入')
})

it('groups actual yields by date and month and opens records behind a point', async () => {
  await render(overview(batch('LV-1', '2026-09-01', 0), batch('LV-2', '2026-09-01', 30),
    batch('LV-3', '2026-09-02', 60)), { product: 'LV' })
  async function choose(label: string) {
    const target = [...host.querySelectorAll('label')].find(e => e.textContent === label)
    expect(target).toBeDefined()
    await act(async () => target!.click())
  }
  await choose('总产量')
  expect(option().series[0].data).toEqual([30, 60])
  await choose('按月')
  expect(option().series[0].data).toEqual([90])
  await choose('平均单批')
  expect(option().series[0].data).toEqual([30])
  const events = chart.mock.lastCall![0] as unknown as { onEvents: { click: (point: { dataIndex: number; seriesIndex: number }) => void } }
  await act(async () => events.onEvents.click({ dataIndex: 0, seriesIndex: 0 }))
  expect(document.querySelector('[role="dialog"]')?.textContent).toContain('LV-2')
})

it('图例在同比开关之前，随普通与同比模式切换，空图不显示图例', async () => {
  const query = { product: 'MC' }
  await render(overview(batch('本期', '2026-12-03', 35653.65)), query)
  const legend = () => host.querySelector('[role="group"][aria-label="产量图例"]')
  const toggle = host.querySelector('[role="switch"]')!
  expect(legend()?.textContent).toBe('单批放罐产量')
  expect(legend()!.compareDocumentPosition(toggle) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(option().legend).toBeUndefined()
  await clickCompare()
  expect(legend()?.textContent).toBe('本期平均单批产量去年同期平均单批产量')
  expect(host.querySelectorAll('[aria-label="产量图例"]')).toHaveLength(1)
  await render(overview(), query)
  expect(legend()).toBeNull()
})

it('普通和同比图按可见产量留出适度余量，并保留真实产量与缺数日期', async () => {
  await render(overview(
    batch('A', '2026-12-03', 35653.65),
    batch('B', '2026-12-04', 35698.85),
    batch('C', '2026-12-05', 35698.52),
  ), { product: 'MC', date_from: '2026-12-03', date_to: '2026-12-05' })
  const extent = { min: 35653.65, max: 35698.85 }
  expect(option().yAxis.min(extent)).toBe(32000)
  expect(option().yAxis.max(extent)).toBe(39000)
  expect(option().series[0]).toMatchObject({
    smoothMonotone: 'x',
    data: [35653.65, 35698.85, 35698.52],
  })
  expect(option().series[0].smooth).toBeGreaterThan(0)
  expect(option().series[0].smooth).toBeLessThan(0.2)
  load.mockResolvedValueOnce({ code: 200, data: overview(batch('旧批', '2025-12-03', 29000)) })
  await clickCompare()
  expect(option().yAxis.min({ ...extent, min: 29000 })).toBe(26000)
  expect(option().yAxis.min({ min: 0, max: 35698.85 })).toBe(0)
  expect(option().yAxis.max({ min: 0, max: 0 })).toBeGreaterThan(0)
  const small = { min: 0.38, max: 0.38 }
  expect(option().yAxis.min(small)).toBeLessThan(small.min)
  expect(option().yAxis.max(small)).toBeGreaterThan(small.max)
  for (const line of option().series) {
    expect(line.smoothMonotone).toBe('x')
    expect(line.smooth).toBeGreaterThan(0)
  }
  expect(option().series[1].data).toEqual([29000, null, null])
})

it('默认显示最近20批，无日期时拖动窗口同步同比范围，直接使用同一组罐的历史', async () => {
  const records = Array.from({ length: 22 }, (_, i) =>
    batch('MC-' + i, '2026-01-' + String(i + 1).padStart(2, '0'), i))
  await render(overview(...records, batch('旧1', '2025-01-01', 100), batch('旧4', '2025-01-04', 40)),
    { product: 'MC', ferment_tank_no: 'A304' })
  expect(option().xAxis.data).toHaveLength(20)
  expect(option().xAxis.data[0]).toBe('2026-01-03 · MC-2')
  await clickCompare()
  expect(option().xAxis.data[0]).toBe('2026-01-03')
  expect(option().series[1].data.slice(0, 2)).toEqual([null, 40])
  const start = host.querySelector<HTMLElement>('[role="slider"][aria-label="起始批次"]')!
  for (let i = 0; i < 2; i++) {
    await act(async () => { start.dispatchEvent(new KeyboardEvent('keydown', {
      key: 'ArrowLeft', keyCode: 37, bubbles: true,
    })) })
  }
  expect(option().xAxis.data[0]).toBe('2026-01-01')
  expect(option().series[1].data[0]).toBe(100)
  expect(load).not.toHaveBeenCalled()
})

it('明确日期沿用产品和罐号查询整段同期，日均包含零产量，闰日及缺数的日子留空', async () => {
  const query = { product: 'MC', seed_tank_no: 'A102', ferment_tank_no: 'A304',
    date_from: '2024-02-28', date_to: '2024-03-02' }
  const data = overview(batch('A', '2024-02-28', 0), batch('B', '2024-02-28', 80),
    batch('C', '2024-02-29', 60))
  load.mockResolvedValue({ code: 200, data: overview(batch('旧1', '2023-02-28', 90), batch('旧2', '2023-03-02', 70)) })
  await render(data, query)
  await clickCompare()
  expect(load).toHaveBeenCalledExactlyOnceWith({ ...query, date_from: '2023-02-28', date_to: '2023-03-02' })
  expect(option().xAxis.data).toEqual(['2024-02-28', '2024-02-29', '2024-03-01', '2024-03-02'])
  expect(option().series[0].data).toEqual([40, 60, null, null])
  expect(option().series[1].data).toEqual([90, null, null, 70])
  expect(option().series[0].tooltip.valueFormatter(40, 0)).toBe('40 kg（2 批）')
  await render(data, { ...query, batch_no: 'A' })
  expect(host.querySelector<HTMLButtonElement>('[role="switch"]')?.disabled).toBe(true)
  expect(host.textContent).toContain('清除批号')
  expect(load).toHaveBeenCalledTimes(1)
})

it('同期失败可重试，仅有去年数据时仍绘制，切换筛选后忽略旧结果', async () => {
  const query = { product: 'MC', date_from: '2026-09-01', date_to: '2026-09-30', ferment_tank_no: 'A304' }
  const data = overview()
  let finish!: (result: unknown) => void
  load.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    .mockRejectedValueOnce(new Error('offline'))
    .mockResolvedValueOnce({ code: 200, data: overview(batch('旧批', '2025-09-05', 25)) })
  await render(data, query)
  await clickCompare()
  await render(data, { ...query, ferment_tank_no: 'A311' })
  expect(host.textContent).toContain('去年同期产量加载失败')
  await act(async () => { finish({ code: 200, data: overview(batch('旧查询', '2025-09-05', 99)) }) })
  expect(host.textContent).toContain('去年同期产量加载失败')
  const retry = [...host.querySelectorAll('button')].find(b => b.textContent?.replace(/\s/g, '') === '重试')!
  await act(async () => { retry.click() })
  expect(option().series[1].data).toEqual([25])
  expect(host.textContent).toContain('本期暂无')
})

it('只选闰日时不借用去年 2 月 28 日的产量', async () => {
  await render(overview(batch('本期', '2024-02-29', 30), batch('旧批', '2023-02-28', 20)),
    { product: 'MC', date_from: '2024-02-29', date_to: '2024-02-29' })
  await clickCompare()
  expect(load).not.toHaveBeenCalled()
  expect(option().series[1].data).toEqual([null])
  expect(host.textContent).toContain('去年无对应日期')
})

it('同期跨闰日超过接口 92 天限制时仍按月日匹配', async () => {
  load.mockResolvedValueOnce({ code: 200, data: overview(
    batch('闰日', '2024-02-29', 80), batch('三月', '2024-03-01', 40), batch('范围外', '2024-04-03', 60),
  ) })
  await render(overview(batch('本期', '2025-03-01', 50)),
    { product: 'MC', date_from: '2025-01-01', date_to: '2025-04-02' })
  await clickCompare()
  expect(load).toHaveBeenCalledExactlyOnceWith({ product: 'MC', date_from: undefined, date_to: undefined })
  expect(option().xAxis.data).toEqual(['2025-03-01'])
  expect(option().series[1].data).toEqual([40])
})

it('excludes disputed FA tank assignments from tank totals but keeps the registered batch in product totals', async () => {
  const data = overview(
    { ...batch('FA26322', '2026-12-09', 10), actual_tanks: ['304A'] },
    { ...batch('FA26321', '2026-12-08', 30), actual_tanks: ['303A'], review_reason: '罐号不一致' },
  )
  await render(data, { product: 'FA', ferment_tank_no: '304A' })
  expect(option().series[0].data).toEqual([10])
  await render(data, { product: 'FA' })
  expect(option().series[0].data).toEqual([30, 10])
})
