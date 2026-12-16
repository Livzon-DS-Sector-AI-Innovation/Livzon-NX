/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import type { EChartsOption } from 'echarts'
import type { Fa450Snapshot, Fa450SourceRow } from '@/lib/fa450-source'
import BatchProcessComparison from './BatchProcessComparison'

vi.mock('@/components/shared/ThemedSeriesChart', () => ({
  default: ({ option }: { option: EChartsOption }) =>
    <div role="img" aria-label="对比曲线" data-series={JSON.stringify(option.series)} />,
}))

const snapshot: Fa450Snapshot = {
  version: 'test', url: 'https://example.test/sheets/demo', app_id: '', auto_sync: false, rows: [],
  sheets: [{ section: 'ph', title: 'pH', url: 'https://example.test/sheets/demo?sheet=a',
    headers: [{}, { G: '接后', H: '2h', I: '4h' }] }],
}

const batchNos = ['LV-12345', 'LV-12346']
async function renderCase(percent: boolean) {
  const rows = new Map<string, Fa450SourceRow[]>(batchNos.map((batch, index) => [batch, [{
    batch, section: 'ph', row: index + 3, formulas: {},
    values: index === 0 ? { G: '0', H: '—', I: '0.5' }
      : percent ? { G: '60%', H: '65%', I: '67%' } : { G: '6.0', H: '6.5', I: '6.7' },
  }]]))
  const headers: Record<string, string>[] = [
    { G: '溶氧%' }, { G: '接后', H: '2h', I: '4h', J: '平均值（%）' },
  ]
  const source = percent ? { ...snapshot, sheets: snapshot.sheets?.map(sheet => ({ ...sheet, headers })) } : snapshot
  const root = createRoot(document.createElement('div'))
  await act(async () => {
    root.render(<BatchProcessComparison rows={rows} selected={batchNos} snapshot={source}
      batches={batchNos.map(number => ({ number, tanks: ['301B'] }))} onClose={() => undefined} />)
  })
  return root
}

it('draws both batches without connecting missing measurements and retains zero', async () => {
  const root = await renderCase(false)
  try {
    const chart = document.querySelector('[aria-label="对比曲线"]')
    expect(JSON.parse(chart?.getAttribute('data-series') ?? 'null')).toMatchObject([
      { name: 'LV-12345', smooth: false, connectNulls: false, data: [[0, 0], [2, null], [4, 0.5]] },
      { name: 'LV-12346', data: [[0, 6], [2, 6.5], [4, 6.7]] },
    ])
  } finally { act(() => root.unmount()) }
})

it('prevents comparing explicit percentages with raw fractions even under a percentage header', async () => {
  const root = await renderCase(true)
  try {
    expect(document.body.textContent).toContain('所选原表读数单位不一致')
    expect(document.querySelector('[aria-label="对比曲线"]')).toBeNull()
  } finally { act(() => root.unmount()) }
})
