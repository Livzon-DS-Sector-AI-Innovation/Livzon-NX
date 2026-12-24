/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from 'antd'
import { expect, it, vi } from 'vitest'
import type { components } from '@/types/generated/schema'
import FaInquiryResult from './FaInquiryResult'

const chart = vi.hoisted(() => vi.fn())
vi.mock('@/components/shared/ThemedSeriesChart', () => ({
  default: ({ option }: { option: unknown }) => {
    chart(option)
    return null
  },
}))

type Item = components['schemas']['InquiryItem']

function turn(sequence: number, amounts: number[]): Item {
  const rows = amounts.map(kg => ({
    batch: 'FA10' + kg, day: '2026-01-01', tank: '', kind: '已登记', detail: '', kg,
  }))
  const groups = rows.map(r => ({ label: r.batch, count: 1, total: r.kg, average: r.kg }))
  const total = amounts.reduce((a, b) => a + b)
  return {
    sequence, created_at: '2026-01-02T00:00:00Z', question: sequence === 1 ? '最近五批' : '去掉最高和最低',
    answer: {
      plan: { datasets: ['output'], group: 'batch', metric: 'sum', order: 'recent', report: false },
      summary: '合计 ' + total + ' kg', interpretation: rows.length + ' 批缺少实际罐号',
      tables: [{
        name: '放罐产量', source: 'output', comparison: false, note: '按实际放罐日统计',
        stats: { label: '本期', count: rows.length, total, average: total / rows.length },
        groups, rows, group_count: groups.length,
      }],
    },
  }
}

it('keeps the chart, summary and visible detail scoped to the same follow-up', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const host = document.createElement('div')
  document.body.appendChild(host)
  const root = createRoot(host)
  const first = turn(1, [100, 200, 300, 400, 900])
  const next = turn(2, [200, 300, 400])
  const render = (items: Item[]) => act(async () => {
    root.render(<App>{items.map(item =>
      <FaInquiryResult key={item.sequence} item={item} thread="current" exportable library={vi.fn()} />
    )}</App>)
  })
  try {
    await render([first])
    await render([first, next])
    const articles = host.querySelectorAll('article')
    expect(articles[0].textContent).toContain('合计 1900 kg')
    expect(articles[1].textContent).toContain('合计 900 kg')
    expect(articles[1].textContent).toContain('3 批缺少实际罐号')
    expect(articles[1].textContent).toContain('查看明细（3 条）')
    expect([...articles[1].querySelectorAll('tbody a')].map(a => a.textContent))
      .toEqual(['FA10200', 'FA10300', 'FA10400'])
    expect(articles[1].textContent).not.toMatch(/FA10100|FA10900/)
    expect(chart).toHaveBeenLastCalledWith(expect.objectContaining({
      xAxis: expect.objectContaining({ data: ['FA10200', 'FA10300', 'FA10400'] }),
      series: [expect.objectContaining({ data: [200, 300, 400] })],
    }))
  } finally {
    await act(async () => root.unmount())
    host.remove()
    vi.unstubAllGlobals()
  }
})
