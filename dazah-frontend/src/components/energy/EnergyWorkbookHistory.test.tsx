/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { ConfigProvider, theme } from 'antd'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, it, vi } from 'vitest'
import { EnergyWorkbookHistory } from './EnergyWorkbookHistory'

it.each([false, true])('loads only the selected cell and retries failed history (dark=%s)', async dark => {
  const request = vi.fn().mockResolvedValueOnce(Response.json({ message: '无权查询' }, { status: 403 }))
    .mockResolvedValueOnce(Response.json({ data: {
      original: { status: 'complete', value: '10', provenance: { source_kind: 'excel' } },
      changes: [{ version: 2, source: 'workbook_edit', actor: '张三', before: '10', after: '=C2', reason: '核对抄表', created_at: '2026-07-01T12:00:00Z' }],
    } }))
  vi.stubGlobal('fetch', request)
  const client = new QueryClient()
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  try {
    await act(async () => root.render(<ConfigProvider theme={{ algorithm: dark ? theme.darkAlgorithm : theme.defaultAlgorithm }}>
      <QueryClientProvider client={client}>
        <EnergyWorkbookHistory dataset="电量" day="2026-07-01" column={{ key: '2', label: '电量', value_kind: 'usage', unit: '', quantity_kind: '' }}
          cell={{ status: 'complete', value: '12', edit_input: { kind: 'formula', content: '=C2' }, provenance: { formula: '=C2', sources: [{ sheet: '电量', cell: 'C2', value: '12' }] } }}
          onClose={vi.fn()} />
      </QueryClientProvider>
    </ConfigProvider>))
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 30)) })
    const url = new URL(request.mock.calls[0][0], 'http://localhost')
    expect(url.pathname).toBe('/api/v1/energy/reporting/workbook/history')
    expect(Object.fromEntries(url.searchParams)).toEqual({ dataset: '电量', day: '2026-07-01', column: '2' })
    expect(document.body.textContent).toContain('无权查询')
    const retry = [...document.querySelectorAll('button')].find(item => item.textContent?.replaceAll(' ', '') === '重试')
    await act(async () => { retry?.click(); await new Promise(resolve => setTimeout(resolve, 30)) })
    for (const text of ['张三', '10 → =C2', '核对抄表', 'Excel 导入', '电量!C2 = 12']) expect(document.body.textContent).toContain(text)
  } finally {
    await act(async () => root.unmount())
    vi.unstubAllGlobals()
    client.clear()
    host.remove()
  }
})
