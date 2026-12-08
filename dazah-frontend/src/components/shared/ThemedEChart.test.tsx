/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import { init } from 'echarts'
import type { EChartsReactProps } from 'echarts-for-react'
import ThemedEChart from './ThemedEChart'
import { readAgentChart } from '@/lib/agent-chart-data'
import { setAppearance } from '@/lib/useAppearance'

type ChartProps = EChartsReactProps & { 'data-agent-chart-loading'?: boolean }
const received = vi.hoisted(() => ({ props: null as ChartProps | null }))
vi.mock('echarts-for-react', () => ({ default: (props: ChartProps) => {
  received.props = props
  return <div
    data-chart-theme={props.theme || 'default'}
    data-agent-chart-loading={props['data-agent-chart-loading']}
  />
} }))

it('updates a mounted chart when appearance changes, preserving events, renderer and loading options', async () => {
  window.localStorage.clear()
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  const click = vi.fn()
  const option = { tooltip: { backgroundColor: '#fff' }, series: [{ type: 'pie', data: [1, 2] }] }
  try {
    await act(async () => root.render(<ThemedEChart option={option} onEvents={{ click }} opts={{ renderer: 'svg' }} notMerge showLoading />))
    await act(async () => setAppearance('dark'))
    expect(host.querySelector('[data-chart-theme="dark"]')).not.toBeNull()
    expect(received.props?.option.tooltip.backgroundColor).toBe('#2b2b30')
    expect(received.props?.opts?.renderer).toBe('svg')
    expect(received.props?.onEvents?.click).toBe(click)
    expect(received.props?.notMerge).toBe(true)
    await act(async () => setAppearance('light'))
    expect(received.props?.option).toBe(option)
    expect(host.querySelector('[data-chart-theme="default"]')).not.toBeNull()
  } finally {
    await act(async () => root.unmount())
    host.remove()
    window.localStorage.clear()
  }
})

it('registers the ready chart for the assistant and hides its data while loading', async () => {
  const host = document.createElement('div')
  const root = createRoot(host)
  const onChartReady = vi.fn()
  const option = { series: [{ type: 'pie' as const, name: '设备状态', data: [{ name: '在用', value: 2 }] }] }
  await act(async () => root.render(<ThemedEChart option={option} onChartReady={onChartReady} showLoading />))
  const node = host.querySelector<HTMLDivElement>('[data-chart-theme]')
  if (!node) throw new Error('Chart host was not rendered')
  const chart = init(node, undefined, { renderer: 'svg', ssr: true, width: 320, height: 240 })
  try {
    chart.setOption(option)
    received.props?.onChartReady?.(chart)
    expect(onChartReady).toHaveBeenCalledExactlyOnceWith(chart)
    expect(readAgentChart(node, () => false)).toBeUndefined()

    await act(async () => root.render(<ThemedEChart option={option} onChartReady={onChartReady} />))
    expect(readAgentChart(node, () => false)).toEqual({
      title: '设备状态',
      data: '设备状态：在用=2',
      truncated: false,
    })
  } finally {
    chart.dispose()
    await act(async () => root.unmount())
  }
})
