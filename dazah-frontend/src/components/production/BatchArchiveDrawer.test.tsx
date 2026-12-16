/* @vitest-environment happy-dom */

import { App } from 'antd'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { components } from '@/types/generated/schema'
import BatchArchiveDrawer from './BatchArchiveDrawer'

vi.mock('@/hooks/usePagePermissions', () => ({
  usePagePermissions: () => ({ canOperate: true, canExport: true }),
}))
vi.mock('@/actions/production', () => ({ confirmBatchArchive: vi.fn() }))

type ArchivedBatch = components['schemas']['BatchArchive']

function archived(version: number, weight: number): ArchivedBatch {
  return {
    digest: 'a'.repeat(64), version, missing: [],
    versions: [
      { version: 2, author: '复核员', reason: '实绩复核', missing_reason: '', digest: 'b'.repeat(64), created_at: '2026-12-15T02:00:00Z' },
      { version: 1, author: '记录员', reason: '首次归档', missing_reason: '', digest: 'a'.repeat(64), created_at: '2026-12-14T02:00:00Z' },
    ],
    content: {
      product: 'MV', photos: [], downtime: [{
        id: 'stop', repair_id: null, equipment_id: 'device', workshop_code: '103', equipment_name: '304B',
        started_at: '2026-12-06T02:00:00Z', ended_at: '2026-12-06T03:00:00Z',
        reason: '停机', revision: version, impacts: [{
          id: 'impact', product: 'MV', batch_no: 'MV-29999', outcome: 'reduced',
          note: '复核', confirmed_by: '登记员', loss_confirmed_at: '2026-12-07T03:00:00Z',
          loss_kg: version === 2 ? 12.345 : 0,
        }],
      }],
      batch: {
        batch_no: 'MV-29999', members: ['MV-29999'], actual_tanks: ['304B'],
        inoculated_at: '2026-12-05T02:00:00Z', dumped_at: '2026-12-14T01:00:00Z',
        yield_kg: weight, events: [], changes: [], anomalies: [], missing: [],
      },
    },
  }
}

afterEach(() => vi.unstubAllGlobals())

describe('batch archive viewer', () => {
  it('shows the last saved version if live data is gone and compares its predecessor', async () => {
    const fetcher = vi.fn(async (url: string) => Response.json({
      data: url.includes('version=1') ? archived(1, 2345) : archived(2, 6789),
    }))
    vi.stubGlobal('fetch', fetcher)
    const container = document.createElement('div')
    document.body.append(container)
    const root = createRoot(container)
    try {
      await act(async () => {
        root.render(<App><BatchArchiveDrawer product="MV" batch="MV-29999" onClose={() => undefined} /></App>)
      })
      await act(async () => { await new Promise(resolve => setTimeout(resolve, 30)) })
      expect(document.body.textContent).toContain('归档 V2')
      expect(document.body.textContent).toContain('6789')
      expect(document.body.textContent).not.toContain('修订归档')
      const compare = Array.from(document.querySelectorAll('button'))
        .find(node => node.textContent === '与上一版对比')
      expect(compare).toBeDefined()
      await act(async () => { compare?.click() })
      expect(fetcher.mock.calls.some(([url]) => url.includes('version=1'))).toBe(true)
      expect(document.body.textContent).toContain('批次档案版本对比')
      expect(document.body.textContent).toContain('2345')
      expect(document.body.textContent).toContain('12.345 kg')
      expect(document.body.textContent).toContain('0 kg')
    } finally {
      act(() => root.unmount())
      container.remove()
    }
  })
})

it('pins PDF export to the version displayed when live sources are missing', async () => {
  const fetcher = vi.fn(async (url: string) => url.includes('/export?')
    ? new Response('fake pdf') : Response.json({ data: archived(2, 1234) }))
  vi.stubGlobal('fetch', fetcher)
  const download = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined)
  const root = createRoot(document.createElement('div'))
  try {
    await act(async () => {
      root.render(<App><BatchArchiveDrawer product="MV" batch="MV-29999" onClose={() => undefined} /></App>)
    })
    const button = Array.from(document.querySelectorAll('button')).find(node => node.textContent === '导出 PDF')
    expect(button).toBeDefined()
    await act(async () => { button?.click() })
    const url = fetcher.mock.calls.find(([path]) => path.includes('/export?'))?.[0]
    expect(url).toContain('version=2')
    expect(download).toHaveBeenCalledOnce()
  } finally {
    download.mockRestore()
    act(() => root.unmount())
  }
})

it('detects a tank-only change and its handling status in version comparison', async () => {
  const fetcher = vi.fn(async (url: string) => {
    const current = !url.includes('version=1')
    const data = archived(current ? 2 : 1, 1200)
    data.content.downtime = []
    data.content.batch.changes = [{
      id: '1', event_date: '2026-12-05', stage: 'ferment', stage_label: '发酵',
      batch_no: 'MV-29999', change_kind: 'moved', change_label: '挪批',
      tank_no: '301B', new_tank_no: current ? '304B' : '303B',
      old_at: '2026-12-05T12:00', new_at: '2026-12-05T12:00', dismissed: current, restored: false, explained: false,
    }]
    return Response.json({ data })
  })
  vi.stubGlobal('fetch', fetcher)
  const root = createRoot(document.createElement('div'))
  try {
    await act(async () => {
      root.render(<App><BatchArchiveDrawer product="MV" batch="MV-29999" onClose={() => undefined} /></App>)
    })
    const compare = Array.from(document.querySelectorAll('button')).find(node => node.textContent === '与上一版对比')
    expect(compare).toBeDefined()
    await act(async () => { compare?.click() })
    const text = document.querySelector('.ant-modal')?.textContent
    expect(text).toContain('303B')
    expect(text).toContain('304B')
    expect(text).toContain('不用处理')
  } finally { act(() => root.unmount()) }
})

it('discards a late comparison after refreshing to a newer archive', async () => {
  let version = 2
  let resolvePrevious!: (response: Response) => void
  const previous = new Promise<Response>(resolve => { resolvePrevious = resolve })
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url.includes('version=1')) return previous
    const data = archived(version, 6789)
    if (version === 3) data.versions.unshift({ ...data.versions[0], version })
    return Response.json({ data })
  }))
  const root = createRoot(document.createElement('div'))
  const click = async (label: string) => {
    const button = Array.from(document.querySelectorAll('button')).find(node => node.textContent?.replace(/\s/g, '') === label)
    expect(button).toBeDefined()
    await act(async () => { button?.click() })
  }
  try {
    await act(async () => {
      root.render(<App><BatchArchiveDrawer product="MV" batch="MV-29999" onClose={() => undefined} /></App>)
    })
    await click('与上一版对比')
    version = 3
    await click('刷新')
    expect(document.body.textContent).toContain('归档 V3')
    await act(async () => { resolvePrevious(Response.json({ data: archived(1, 1234) })) })
    expect(document.body.textContent).not.toContain('批次档案版本对比')
    expect(document.body.textContent).not.toContain('1234')
  } finally { act(() => root.unmount()) }
})
