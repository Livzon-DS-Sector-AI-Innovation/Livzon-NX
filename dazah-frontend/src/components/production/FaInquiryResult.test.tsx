/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from 'antd'
import { expect, it, vi } from 'vitest'
import type { InsightScope } from '@/lib/production-workbench'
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
type Source = components['schemas']['InquiryTable']['source']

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

const links: [InsightScope['product'], string, InsightScope['stage'], Source, string, string][] = [
  ['MV', '103', 'fermentation', 'statin', 'MV-26001/002', '/production/batches/workshop/103/lovastatin?product=MV&batch=MV-26001%2F002'],
  ['FA', '103', 'fermentation', 'fa450', 'FA10001', '/production/batches/workshop/103/phenylalanine?batch=FA10001'],
  ['MC', '101-2', 'fermentation', 'ledger', 'MC-10001', '/production/batches/workshop/101-2?product=MC&batch=MC-10001'],
  ['TY', 'unassigned', 'fermentation', 'ledger', 'TY-10001', '/production/anomalies?product=TY&all=1&batch=TY-10001'],
  ['DR', '102-1', 'fermentation', 'daily', '', '/production/daily-report?product=DR&day=2026-01-01'],
  ['DR', '102-1', 'fermentation', 'schedule', 'DR-10001', '/production/scheduling?product=DR'],
  ['FL', 'unassigned', 'premix', 'inbound', 'FL-10001', '/production?product=FL'],
  ['MC', '201-2-mc', 'extraction', 'receipts', 'MC-101-10001', '/production/batches/workshop/201-2/crude-extraction'],
  ['DR', '201-3', 'extraction', 'receipts', 'DR-10001', '/production/batches/workshop/201-3/crude-extraction'],
  ['MV', 'pending-extract', 'extraction', 'extract_plan', '', '/production/plan'],
  ['LV', 'pending-extract', 'extraction', 'reported', '', '/production/plan'],
  ['TY', 'pending-extract', 'extraction', 'finished', '', '/warehouse/product/inbound-ledger'],
  ['DR', '201-3', 'extraction', 'confirmed', 'DR-10001', '/warehouse/product/inbound-detail'],
  ['LN', 'pending-extract', 'extraction', 'unconfirmed', 'LN-10001', '/warehouse/product/inbound-detail'],
  ['FA', '203', 'extraction', 'receipts', 'FA10001', '/production/batches/workshop/203'],
]

it.each(links)('opens the correct ledger for %s in %s (%s, %s)', async (product, workshop, stage, source, batch, href) => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const host = document.createElement('div')
  document.body.appendChild(host)
  const root = createRoot(host)
  const item = turn(2, [150])
  const table = item.answer.tables[0]
  item.answer.plan.datasets = [source]
  table.source = source
  table.rows[0].batch = batch
  try {
    await act(async () => root.render(<App>
      <FaInquiryResult scope={{ product, workshop, stage }} item={item} thread="current" exportable={false} library={vi.fn()} />
    </App>))
    const anchors = [...host.querySelectorAll('a')]
    expect(anchors.find(a => a.textContent?.includes('查看来源'))?.getAttribute('href')).toBe(href)
    if (['statin', 'ledger', 'receipts', 'fa450'].includes(source)) {
      expect(anchors.find(a => a.textContent === batch)?.getAttribute('href')).toBe(href)
    }
    if (source === 'receipts') expect(host.textContent).toContain('产品量 (kg)')
    if (source === 'inbound') expect(host.textContent).toContain('入库量 (kg)')
    expect(host.textContent).not.toContain('导出 Excel')
  } finally {
    await act(async () => root.unmount())
    host.remove()
    vi.unstubAllGlobals()
  }
})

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
