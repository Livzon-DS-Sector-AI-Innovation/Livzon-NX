/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { App, ConfigProvider } from 'antd'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { getAntdTheme } from '@/lib/antd-theme'
import BatchProgressBar, { type BatchProgressBarProps } from './batch-progress-bar'

const empty: BatchProgressBarProps = {
  doneCount: 0, pendingCount: 0, runningCount: 0, idleCount: 0,
  doneYieldKg: null, plannedCapacityKg: null,
}

const production = {
  doneCount: 20, pendingCount: 1, runningCount: 2, idleCount: 8,
  doneYieldKg: 571417.71, plannedCapacityKg: 945500,
}

describe('BatchProgressBar', () => {
  let root: Root
  let container: HTMLElement

  beforeEach(() => {
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
  })

  afterEach(() => {
    act(() => root.unmount())
    container.remove()
  })

  async function render(props: Partial<BatchProgressBarProps>, mode: 'light' | 'dark' = 'light') {
    await act(async () => {
      root.render(
        <ConfigProvider theme={getAntdTheme(mode)}>
          <App><BatchProgressBar {...empty} {...props} /></App>
        </ConfigProvider>,
      )
    })
  }

  const gauge = () => container.querySelector('[role="progressbar"]')
  const share = (key: string) => container.querySelector<HTMLElement>(`[data-testid="batch-seg-${key}"]`)
  const option = (name: string) => Array.from(container.querySelectorAll<HTMLElement>('.ant-segmented-item'))
    .find(item => item.textContent?.includes(name))

  it('按实际已录产量批次显示，四种状态均提供批数和占比', async () => {
    await render({ doneCount: 13, pendingCount: 6, runningCount: 3, idleCount: 8 })
    expect(gauge()?.getAttribute('aria-label')).toBe('批次完成率')
    expect(gauge()?.getAttribute('aria-valuetext')).toContain('43.33%')
    expect(container.textContent).toContain('13 / 30 批')
    expect(Array.from(container.querySelectorAll('li'), item => item.textContent)).toEqual([
      '已完成13 批43.33%', '待出产量6 批20%', '运行中3 批10%', '未开始8 批26.67%',
    ])
    expect(container.querySelector('canvas, [data-testid="batch-progress-arrow"]')).toBeNull()
  })

  it('无计划时不虚构完成率，产量选项禁用', async () => {
    await render({})
    expect(gauge()).toBeNull()
    expect(container.textContent).toContain('暂无批次')
    expect(container.textContent).not.toContain('0%')
    expect(option('产量')?.querySelector('input')?.disabled).toBe(true)
  })

  it.each([
    { pendingCount: 21, runningCount: 9, idleCount: 4 },
    { pendingCount: 0, runningCount: 10, idleCount: 0 },
    { pendingCount: 10, runningCount: 0, idleCount: 0 },
    { pendingCount: 0, runningCount: 2, idleCount: 9 },
  ])('零完成不画弧，状态条按全部批次精确占比 $pendingCount / $runningCount / $idleCount', async props => {
    await render(props)
    const total = props.pendingCount + props.runningCount + props.idleCount
    expect(gauge()?.getAttribute('aria-valuenow')).toBe('0')
    expect(gauge()?.querySelector('[data-testid="progress-arc"]')).toBeNull()
    expect(share('done')?.style.width).toBe('0%')
    expect(share('pending')?.style.width).toBe(`${props.pendingCount / total * 100}%`)
    expect(share('running')?.style.width).toBe(`${props.runningCount / total * 100}%`)
    expect(share('idle')?.style.width).toBe(`${props.idleCount / total * 100}%`)
  })

  it('先加载空看板再获得产能，切换统计方式不影响各状态的批次占比', async () => {
    await render({})
    await render(production)
    expect(gauge()?.getAttribute('aria-label')).toBe('产量达成率')
    expect(gauge()?.getAttribute('aria-valuetext')).toContain('60.44%')
    expect(container.textContent).toContain('571,417.71 / 945,500 kg')
    const width = share('done')?.style.width
    expect(width).toBe(`${20 / 31 * 100}%`)
    await act(async () => { option('批次数量')?.click() })
    expect(gauge()?.getAttribute('aria-valuetext')).toContain('64.52%')
    expect(share('done')?.style.width).toBe(width)
    expect(container.textContent).toContain('20 / 31 批')
    await act(async () => { option('产量')?.click() })
    expect(gauge()?.getAttribute('aria-valuetext')).toContain('60.44%')
    await render({ ...production, plannedCapacityKg: 0 })
    expect(gauge()?.getAttribute('aria-label')).toBe('批次完成率')
    expect(option('批次数量')?.querySelector('input')?.checked).toBe(true)
    expect(option('产量')?.querySelector('input')?.disabled).toBe(true)
  })

  it.each([[945500, '100%'], [1134600, '120%']] as const)('产量 %s 时圆环封顶，数值保留实际达成率', async (kg, label) => {
    await render({ ...production, doneYieldKg: kg })
    expect(gauge()?.getAttribute('aria-valuenow')).toBe('100')
    expect(gauge()?.getAttribute('aria-valuetext')).toContain(label)
    expect(gauge()?.querySelector('[data-testid="progress-arc"]')?.getAttribute('stroke-dasharray')).toBe('100 100')
  })

  it('已录零产量、未录产量、未设计划三种情况分开显示', async () => {
    await render({ ...production, doneYieldKg: 0 })
    expect(gauge()?.getAttribute('aria-valuetext')).toBe('0% · 0 / 945,500 kg')
    expect(gauge()?.querySelector('[data-testid="progress-arc"]')).toBeNull()
    await render({ ...production, doneYieldKg: null })
    expect(container.textContent).toContain('暂无产量数据')
    expect(gauge()?.getAttribute('aria-label')).toBe('批次完成率')
    await render({ ...production, plannedCapacityKg: null, labels: { noPlan: '暂无产销计划' } })
    expect(container.textContent).toContain('暂无产销计划')
    expect(option('产量')?.querySelector('input')?.disabled).toBe(true)
  })

  it('极低进度和即将完成不会显示成零或全部完成', async () => {
    await render({ doneYieldKg: 1, plannedCapacityKg: 100000 })
    expect(gauge()?.getAttribute('aria-valuetext')).toContain('<0.01%')
    await render({ doneYieldKg: 99999, plannedCapacityKg: 100000 })
    expect(gauge()?.getAttribute('aria-valuetext')).toContain('<100%')
  })

  it('历史周期保留统计方式标识并隐藏切换器', async () => {
    await render({ ...production, historical: true })
    expect(container.querySelector('.ant-segmented')).toBeNull()
    expect(gauge()?.textContent).toContain('产量达成率')
  })

  it('深浅色切换保留选择，颜色随主题更新', async () => {
    await render(production)
    await act(async () => { option('批次数量')?.click() })
    const light = gauge()?.getAttribute('style')
    await render(production, 'dark')
    expect(gauge()?.getAttribute('style')).not.toBe(light)
    expect(gauge()?.getAttribute('aria-valuetext')).toContain('64.52%')
    await render(production)
    expect(gauge()?.getAttribute('style')).toBe(light)
  })
})
