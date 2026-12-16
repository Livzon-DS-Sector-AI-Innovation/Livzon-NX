/* @vitest-environment happy-dom */

import { App } from 'antd'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import { confirmDowntimeImpact, updateDowntime } from '@/actions/downtime'
import DowntimePanel from './DowntimePanel'

vi.mock('@/hooks/usePagePermissions', () => ({ usePagePermissions: () => ({ canOperate: true }) }))
vi.mock('@/actions/downtime', () => ({ createDowntime: vi.fn(), updateDowntime: vi.fn(), confirmDowntimeImpact: vi.fn() }))

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

async function clickButton(label: string) {
  const button = Array.from(document.querySelectorAll('button')).find(node => node.textContent?.replace(/\s/g, '') === label)
  expect(button).toBeDefined()
  await act(async () => { button?.click() })
}

const stop = '2026-12-16T00:00:00+08:00'
const now = '2026-12-16T15:48:00+08:00'
const future = '2026-12-20T00:00:00+08:00'

async function editTimes(start: string, end: string | null, check: () => void) {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date(now))
  const row = { id: 'event', equipment_id: 'unit', equipment_name: '104A', workshop_code: '103',
    started_at: start, ended_at: end, revision: 1, reason: '设备检修', impacts: [] }
  vi.stubGlobal('fetch', vi.fn(async () => Response.json({
    data: { items: [row], total: 1, event_count: 1, stopped_minutes: 0 },
  })))
  vi.mocked(updateDowntime).mockResolvedValue({ ok: true, data: { ...row, repair_id: null, revision: 2 } })
  const root = createRoot(document.createElement('div'))
  try {
    await act(async () => {
      root.render(<App><DowntimePanel workshops={[{ code: '103', name: '103车间', is_enabled: true }]}
        onClose={() => undefined} /></App>)
    })
    await clickButton('更新停机')
    await clickButton('保存停机记录')
    // Ant Design renders field errors after async form validation finishes.
    await vi.waitFor(check)
  } finally { act(() => root.unmount()) }
}

it.each([
  [stop, future, 'ended_at', '恢复时间不能晚于当前时间，尚未恢复请留空'],
  [future, null, 'started_at', '停机时间不能晚于当前时间'],
  [stop, stop, 'ended_at', '恢复时间必须晚于停机时间'],
  [now, stop, 'ended_at', '恢复时间必须晚于停机时间'],
] as const)('rejects invalid downtime times %s to %s at the field before writing', async (start, end, field, error) => {
  await editTimes(start, end, () => {
    expect(document.querySelector('#' + field + '_help')?.textContent).toContain(error)
    expect(updateDowntime).not.toHaveBeenCalled()
    expect(document.querySelector('textarea')?.value).toBe('设备检修')
  })
})

it.each([null, now])('allows a missing recovery or recovery exactly at the current time (%s)', async end => {
  await editTimes(stop, end, () => {
    expect(updateDowntime).toHaveBeenCalledWith('event', {
      started_at: new Date(stop).toISOString(), ended_at: end && new Date(end).toISOString(),
      reason: '设备检修', expected_revision: 1,
    })
  })
})

it('uses the repair link only for the first editor opened from the repair record', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => Response.json({
    data: { items: [], total: 0, event_count: 0, stopped_minutes: 0, confirmed_batches: 0,
      confirmed_loss_kg: null, pending_losses: 0 },
  })))
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  try {
    await act(async () => {
      root.render(<App><DowntimePanel workshops={[{ code: '103', name: '103车间', is_enabled: true }]}
        seed={{ id: 'repair', workshop_code: '103', fault_desc: '原检修原因' }} onClose={() => undefined} /></App>)
    })
    expect(document.querySelector('textarea')?.value).toBe('原检修原因')
    await clickButton('Cancel')
    await clickButton('登记停机')
    expect(document.querySelector('textarea')?.value).toBe('')
  } finally {
    act(() => root.unmount())
    host.remove()
  }
})

async function selectFirstImpact() {
  await clickButton('确认批次影响')
  const select = document.querySelector('.ant-modal .ant-select')
  expect(select).toBeTruthy()
  await act(async () => {
    select?.querySelector('input')?.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
  })
  const option = document.querySelector<HTMLElement>('.ant-select-item-option')
  expect(option).toBeTruthy()
  await act(async () => { option?.click() })
  return option
}

it('keeps an impact open after a rejected save and refreshes the totals only on confirmation', async () => {
  const impact = { product: 'MV', batch_no: 'MV-90001', note: '已核对无损失', outcome: 'none', loss_kg: null }
  const row = { id: 'event', equipment_name: '304B', workshop_code: '103', revision: 4,
    started_at: '2026-01-01T00:00:00Z', reason: '检修', impacts: [impact] }
  const fetcher = vi.fn(async (path: string) => Response.json({ data: path.endsWith('candidates')
    ? [] : { items: [row], total: 1, event_count: 1, stopped_minutes: 30 } }))
  vi.stubGlobal('fetch', fetcher)
  const save = vi.mocked(confirmDowntimeImpact)
    .mockResolvedValueOnce({ ok: false, message: '保存失败' })
    .mockResolvedValueOnce({ ok: true, data: {
      ...row, equipment_id: 'device', revision: 5, impacts: [], ended_at: null, repair_id: null,
    } })
  const root = createRoot(document.createElement('div'))
  try {
    await act(async () => {
      root.render(<App><DowntimePanel workshops={[{ code: '103', name: '103车间', is_enabled: true }]}
        onClose={() => undefined} /></App>)
    })
    await selectFirstImpact()
    const initialReads = fetcher.mock.calls.length
    await clickButton('确认该批影响')
    expect(save).toHaveBeenCalledWith('event', { ...impact, loss_kg: 0, expected_revision: 4 })
    expect(document.querySelector('textarea')?.value).toBe(impact.note)
    expect(fetcher.mock.calls).toHaveLength(initialReads)
    await clickButton('确认该批影响')
    expect(save).toHaveBeenCalledTimes(2)
    expect(document.querySelector('input#batch_no')).toBeNull()
    expect(fetcher.mock.calls.at(-1)?.[0]).toBe(fetcher.mock.calls[0][0])
    expect(fetcher.mock.calls.length).toBeGreaterThan(initialReads)
  } finally { act(() => root.unmount()) }
})

it('clears the previous loss and note on a manual batch switch', async () => {
  const impact = { product: 'MV', batch_no: 'MV-90001', note: '第一批损失依据', outcome: 'reduced', loss_kg: 150 }
  const row = { id: 'event', equipment_name: '304B', workshop_code: '103',
    started_at: '2026-01-01T00:00:00Z', reason: '检修', impacts: [impact] }
  vi.stubGlobal('fetch', vi.fn(async (path: string) => Response.json({ data: path.endsWith('candidates')
    ? [{ ...impact, match: 'actual' }] : { items: [row], total: 1, event_count: 1, stopped_minutes: 30 } })))
  const root = createRoot(document.createElement('div'))
  try {
    await act(async () => {
      root.render(<App><DowntimePanel workshops={[{ code: '103', name: '103车间', is_enabled: true }]}
        onClose={() => undefined} /></App>)
    })
    const option = await selectFirstImpact()
    expect(document.querySelector('textarea')?.value).toBe('第一批损失依据')
    const input = document.querySelector<HTMLInputElement>('input#batch_no')
    expect(input?.value).toBe('MV-90001')
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(input, 'MV-90002')
      input?.dispatchEvent(new Event('input', { bubbles: true }))
    })
    expect(input?.value).toBe('MV-90002')
    expect(document.querySelector('textarea')?.value).toBe('')
    expect(document.querySelector<HTMLInputElement>('#loss_kg')?.value).toBe('')
    expect(document.querySelector('.ant-modal')?.textContent).not.toContain('MV-90001')
    expect(option?.textContent).toContain('已确认')
  } finally { act(() => root.unmount()) }
})
