/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { App, ConfigProvider, theme } from 'antd'
import { describe, expect, it, vi } from 'vitest'
import { MvVersionDiff } from './MvSyncHistory'
import { getMvWorkbookSnapshot } from '@/actions/production'
import type { Fa450Snapshot } from '@/lib/fa450-source'

vi.mock('@/actions/production', () => ({ getMvWorkbookSnapshot: vi.fn() }))

describe('MV 版本对比', () => {
  it.each(['light', 'dark'])('按批号筛选后同步更新分类计数和明细 %s', async mode => {
    const versions = [{ version: 'new', synced_at: '2026-12-14T03:00:00Z' }, { version: 'old', synced_at: '2026-12-14T02:00:00Z' }]
    const row = { row: 5, batch: 'X-1', section: 'summary' as const, values: { BF: '原备注' }, formulas: {} }
    const snapshot: Fa450Snapshot = {
      url: '', app_id: '', auto_sync: false, versions, version: 'new',
      rows: [{ ...row, values: { BF: '新备注' } }],
    }
    vi.mocked(getMvWorkbookSnapshot).mockResolvedValue({
      code: 200, message: 'ok', data: { ...snapshot, version: 'old', rows: [row, { ...row, row: 6, batch: 'Y-2' }] },
    })
    const container = document.createElement('div')
    document.body.append(container)
    const root = createRoot(container)
    try {
      await act(async () => root.render(<ConfigProvider theme={{ algorithm: mode === 'dark' ? theme.darkAlgorithm : theme.defaultAlgorithm }}>
        <App><MvVersionDiff snapshot={snapshot} /></App>
      </ConfigProvider>))
      expect(container.textContent).toContain('全部 2')
      expect(container.textContent).toContain('清空 1')
      const input = container.querySelector<HTMLInputElement>('input[placeholder*="搜索批号"]')!
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, 'x-1')
        input.dispatchEvent(new Event('input', { bubbles: true }))
      })
      expect(container.textContent).toContain('全部 1')
      expect(container.textContent).toContain('修改 1')
      expect(container.textContent).toContain('清空 0')
      expect(container.textContent).not.toContain('Y-2')
      expect(container.textContent).toContain('新备注')
    } finally {
      act(() => root.unmount())
      container.remove()
    }
  })
})
