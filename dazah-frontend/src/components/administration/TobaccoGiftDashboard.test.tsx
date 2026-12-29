/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, describe, expect, it, vi } from 'vitest'

const navigation = vi.hoisted(() => ({ refresh: vi.fn() }))

vi.mock('next/navigation', () => ({
  useRouter: () => ({ refresh: navigation.refresh }),
}))

const aiAction = vi.hoisted(() => ({ generate: vi.fn() }))
vi.mock('@/actions/administration', () => ({
  generateTobaccoGiftAiAnalysisAction: (...args: unknown[]) => aiAction.generate(...args),
}))

// ECharts 在 happy-dom 下无画布；这里只断言传入的 option。
const chartOptions = vi.hoisted(() => [] as unknown[])
vi.mock('@/components/shared/ThemedEChart', () => ({
  default: ({ option }: { option: unknown }) => {
    chartOptions.push(option)
    return <div data-testid="chart" />
  },
}))

import {
  TobaccoGiftDashboard,
  buildBarOption,
  formatMoney,
  formatQuantity,
  formatSyncedAt,
  sortByName,
} from './TobaccoGiftDashboard'
import type { TobaccoGiftDashboardStats } from '@/types/administration'

let root: Root | null = null

async function flushUntil(container: HTMLElement, text: string, tries = 100) {
  // useTransition 的异步 Server Action 在微任务+定时器后才能提交
  for (let i = 0; i < tries; i++) {
    if ((container.textContent ?? '').includes(text)) return
    await act(async () => {
      await Promise.resolve()
    })
    await new Promise((resolve) => setTimeout(resolve, 10))
  }
}

function render(node: React.ReactNode) {
  const container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  act(() => {
    root!.render(node)
  })
  return container
}

afterEach(() => {
  act(() => root?.unmount())
  root = null
  document.body.innerHTML = ''
  chartOptions.length = 0
  vi.clearAllMocks()
})

const stats: TobaccoGiftDashboardStats = {
  item_categories: 35,
  item_total_value: 152547,
  item_total_count: 515,
  requisitioned_total: 16,
  inventory_by_item: [{ name: '五粮液', value: 87 }],
  requisition_by_item: [{ name: '茅台', value: 48 }],
  value_by_item: [{ name: '茅台', value: 25194 }],
  requisition_by_employee: [{ name: '张三', value: 12 }],
  inventory_synced_at: '2026-11-09T08:00:00Z',
  requisition_synced_at: '2026-11-09T08:00:00Z',
}

describe('formatters', () => {
  it('formats quantity and money for display', () => {
    expect(formatQuantity(515)).toBe('515')
    expect(formatQuantity(2.5)).toBe('2.5')
    expect(formatMoney(152547)).toBe('¥152,547')
    expect(formatMoney(0.5)).toBe('¥0.5')
  })

  it('renders sync time in Asia/Shanghai regardless of host timezone', () => {
    // 回归：SSR（UTC 容器）与浏览器（东八区）输出不一致曾导致水合报错
    expect(formatSyncedAt('2026-11-09T06:57:19Z')).toContain('14:57:19')
    expect(formatSyncedAt(null)).toBe('尚未同步')
    expect(formatSyncedAt('not-a-date')).toBe('尚未同步')
  })
})

describe('buildBarOption', () => {
  it('sorts bars by item name (pinyin) like the Feishu dashboard axis', () => {
    const option = buildBarOption(
      [
        { name: '摘要', value: 46 },
        { name: '白盒中华', value: 87 },
        { name: '五粮液', value: 36 },
      ],
      '物品总数',
      '#1677ff',
    ) as {
      xAxis: { data: string[]; axisLabel: { rotate: number } }
      series: Array<{ data: number[]; name: string }>
    }
    // 拼音序：白(bai) < 五(wu) < 摘(zhai)；码位序会是 五 < 摘 < 白，可区分
    expect(option.xAxis.data).toEqual(['白盒中华', '五粮液', '摘要'])
    expect(option.series[0].data).toEqual([87, 36, 46])
    expect(option.xAxis.axisLabel.rotate).toBe(45)
    expect(option.series[0].name).toBe('物品总数')
  })

  it('sortByName keeps values attached to their names', () => {
    expect(
      sortByName([
        { name: '茅台', value: 5 },
        { name: '汾酒', value: 6 },
      ]),
    ).toEqual([
      { name: '汾酒', value: 6 },
      { name: '茅台', value: 5 },
    ])
  })

  it('hides bar top labels when there are many bars', () => {
    const many = Array.from({ length: 20 }, (_, index) => ({ name: `物品${index}`, value: index }))
    const option = buildBarOption(many, '物品总数', '#1677ff') as {
      series: Array<{ label: { show: boolean } }>
      grid: { top: number }
    }
    expect(option.series[0].label.show).toBe(false)
    expect(option.grid.top).toBe(12)
  })

  it('uses money formatting for amount charts', () => {
    const option = buildBarOption([{ name: '茅台', value: 25194 }], '总金额', '#1677ff', true) as {
      series: Array<{ label: { formatter: (params: { value: number }) => string } }>
    }
    expect(option.series[0].label.formatter({ value: 25194 })).toBe('¥25,194')
  })
})

describe('TobaccoGiftDashboard', () => {
  it('keeps populated charts when a single series is empty', () => {
    const container = render(<TobaccoGiftDashboard stats={{ ...stats, requisition_by_employee: [] }} />)
    expect(container.querySelectorAll('[data-testid="chart"]')).toHaveLength(3)
    expect(container.textContent).toContain('暂无统计数据')
    expect(container.textContent).toContain('员工领用统计')
  })

  it('renders the four metric cards and four charts', () => {
    const container = render(<TobaccoGiftDashboard stats={stats} />)
    const text = container.textContent ?? ''
    expect(text).toContain('物品品类')
    expect(text).toContain('35')
    expect(text).toContain('¥152,547')
    expect(text).toContain('515')
    expect(text).toContain('已领用物品总数')
    expect(text).toContain('已领用」的领用单数量合计')
    expect(text).toContain('员工领用统计')
    expect(text).toContain('不含已作废')
    expect(container.querySelectorAll('[data-testid="chart"]')).toHaveLength(4)
    expect(text).not.toContain('尚未完成飞书数据绑定')
  })

  it('guides to Feishu settings before tables are bound and synced', () => {
    const container = render(
      <TobaccoGiftDashboard
        stats={{
          ...stats,
          inventory_by_item: [],
          requisition_by_item: [],
          value_by_item: [],
          requisition_by_employee: [],
          inventory_synced_at: null,
          requisition_synced_at: null,
        }}
      />,
    )
    expect(container.textContent).toContain('尚未完成飞书数据绑定')
    expect(container.querySelector('a[href="/admin/settings/feishu"]')).not.toBeNull()
    expect(container.textContent).toContain('暂无统计数据')
  })

  it('warns which table is still missing when only one side is synced', () => {
    const container = render(
      <TobaccoGiftDashboard stats={{ ...stats, inventory_synced_at: null }} />,
    )
    expect(container.textContent).toContain('「物品清单」尚未绑定或同步')
    expect(container.textContent).not.toContain('尚未完成飞书数据绑定')
    expect(container.querySelector('a[href="/admin/settings/feishu"]')).not.toBeNull()
  })

  it('shows the load error without metric cards when stats are unavailable', () => {
    const container = render(<TobaccoGiftDashboard stats={null} error="网络异常" />)
    expect(container.textContent).toContain('仪表台统计加载失败')
    expect(container.textContent).not.toContain('物品品类')
  })

  it('refreshes server data on demand', () => {
    const container = render(<TobaccoGiftDashboard stats={stats} />)
    const button = Array.from(container.querySelectorAll('button')).find((node) =>
      node.textContent?.includes('刷新'),
    )
    expect(button).toBeDefined()
    act(() => {
      button!.click()
    })
    expect(navigation.refresh).toHaveBeenCalledTimes(1)
  })
})

describe('TobaccoGiftApplyButton', () => {
  it('links to the Feishu requisition form in a new tab', async () => {
    const { default: TobaccoGiftApplyButton } = await import('./TobaccoGiftApplyButton')
    const container = render(<TobaccoGiftApplyButton />)
    const link = container.querySelector('a')
    expect(link?.getAttribute('href')).toContain('feishu.cn/share/base/form/')
    expect(link?.getAttribute('target')).toBe('_blank')
    expect(container.textContent).toContain('领用申请')
    expect(container.textContent).not.toContain('飞书表单提交')
  })
})

describe('TobaccoGiftDashboard AI analysis', () => {
  const analysis = {
    summary: '库存与领用整体平稳，无低于预警库存物品。',
    insights: ['宽盒中华领用 91 件居首'],
    anomalies: [],
    suggestions: ['关注烟类库存补货节奏'],
    generated_at: '2026-11-23T08:00:00Z',
  }

  function findButton(container: HTMLElement, text: string) {
    return Array.from(container.querySelectorAll('button')).find((node) =>
      node.textContent?.includes(text),
    )
  }

  it('generates analysis via the server action and renders the sections', async () => {
    aiAction.generate.mockResolvedValue({ ok: true, data: analysis })
    const container = render(<TobaccoGiftDashboard stats={stats} />)
    const button = findButton(container, 'AI 分析')
    expect(button).toBeDefined()

    await act(async () => {
      button!.click()
    })
    await flushUntil(container, '库存与领用整体平稳')

    expect(aiAction.generate).toHaveBeenCalledTimes(1)
    const text = container.textContent ?? ''
    expect(text).toContain('AI 分析')
    expect(text).toContain('关键发现')
    expect(text).toContain('宽盒中华领用 91 件居首')
    expect(text).toContain('管理建议')
    expect(text).toContain('仅供参考，不替代人工核对')
  })

  it('shows a friendly error banner when generation fails', async () => {
    // 结构化错误：后端策划文案原样展示
    aiAction.generate.mockResolvedValue({
      ok: false,
      message: 'AI 分析不可用：模型未配置，请在系统设置中配置模型',
    })
    const container = render(<TobaccoGiftDashboard stats={stats} />)
    const button = findButton(container, 'AI 分析')

    await act(async () => {
      button!.click()
    })
    await flushUntil(container, 'AI 分析生成失败')

    expect(container.textContent).toContain('AI 分析生成失败')
    // 完整原因（模型未配置等）按平台提示框契约收进「了解访问规则」弹窗
    expect(container.textContent).toContain('了解访问规则')
    // 生成失败时 KPI 仍正常展示（分析卡片不渲染）
    expect(container.textContent).toContain('物品品类')
  })

  it('falls back to the default message when the action throws unexpectedly', async () => {
    // Server Action 本应返回结构化结果；这里模拟传输层直接抛出
    aiAction.generate.mockRejectedValue(new TypeError('Failed to fetch'))
    const container = render(<TobaccoGiftDashboard stats={stats} />)
    const button = findButton(container, 'AI 分析')

    await act(async () => {
      button!.click()
    })
    await flushUntil(container, 'AI 分析生成失败')

    // 完整原因收进「了解访问规则」弹窗：网络类异常显示统一文案
    const rulesEntry = findButton(container, '了解访问规则')
    expect(rulesEntry).toBeDefined()
    await act(async () => {
      rulesEntry!.click()
    })
    // 说明弹窗挂在 body 的 portal 上
    await flushUntil(document.body, '网络连接失败，请检查网络后重试')
    expect(document.body.textContent).toContain('网络连接失败，请检查网络后重试')
    expect(container.textContent).not.toContain('关键发现')
  })

  it('hides the result card until the first generation', () => {
    const container = render(<TobaccoGiftDashboard stats={stats} />)
    expect(container.textContent).not.toContain('仅供参考，不替代人工核对')
    expect(aiAction.generate).not.toHaveBeenCalled()
  })
})
