/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { App, ConfigProvider, theme } from 'antd'
import { afterEach, expect, it, vi } from 'vitest'
import { useAuthStore } from '@/stores/auth'
import Page from './page'

const api = vi.hoisted(() => ({ getDailyReport: vi.fn(), archiveDailyReport: vi.fn() }))
vi.mock('next/navigation', () => ({ useSearchParams: () => new URLSearchParams('day=2026-09-20&product=LV') }))
vi.mock('@/actions/production', () => api)
const original = useAuthStore.getState().user
const host = document.createElement('div')
document.body.append(host)
let root: ReturnType<typeof createRoot>
afterEach(() => {
  act(() => root.unmount())
  useAuthStore.setState({ user: original })
  window.history.replaceState({}, '', '/')
  vi.clearAllMocks()
})

const report = {
  digest: 'a'.repeat(64), versions: [], content: { day: '2026-09-20', items: [{
    name: '洛伐他汀', product: 'LV', workshop: '103', planned: 1, actual: 1, output: 133000, month_output: 133000,
    pending: ['待核对罐号'], changes: [], anomalies: [],
    batches: [{ batch_no: 'LV-26053', actual_tanks: ['301B'], dumped_at: '2026-09-20', yield_kg: 133000, yield_source: '飞书' }],
  }] },
}

async function render(admin: boolean, dark = false) {
  useAuthStore.setState({ user: admin ? { id: 'test', name: '测试', role: 'admin' } : null })
  root = createRoot(host)
  await act(async () => root.render(<ConfigProvider theme={{ algorithm: dark ? theme.darkAlgorithm : theme.defaultAlgorithm }}><App><Page /></App></ConfigProvider>))
}

it.each([false, true])('shows linked kg, scope, confirmation and version exports, dark=%s', async dark => {
  api.getDailyReport.mockResolvedValueOnce({ code: 200, data: report })
    .mockResolvedValueOnce({ code: 200, data: { ...report, version: 1, versions: [{ version: 1, digest: report.digest, author: '测试', reason: '首次归档' }] } })
  api.archiveDailyReport.mockResolvedValue({ code: 200, data: { version: 1 } })
  await render(true, dark)
  expect(api.getDailyReport).toHaveBeenCalledWith('2026-09-20', 'LV', 0)
  expect(host.textContent).toContain('133,000')
  expect(host.textContent).toContain('301B')
  expect(host.querySelector('a[href*="LV-26053"]')?.getAttribute('href')).toContain('product=LV')
  expect(host.querySelector('a[href*="format=pdf"]')).toBeTruthy()
  await act(async () => [...host.querySelectorAll('button')].find(b => b.textContent === '确认归档')!.click())
  expect(api.archiveDailyReport).not.toHaveBeenCalled()
  await act(async () => document.querySelector<HTMLButtonElement>('.ant-modal-footer .ant-btn-primary')!.click())
  expect(api.archiveDailyReport).toHaveBeenCalledWith(expect.objectContaining({ digest: report.digest, expected_version: 0, products: 'LV' }))
  expect(host.querySelector('a[href*="version=1"]')).toBeTruthy()
  expect(host.textContent).toContain('首次归档')
})

it('does not load reports without grants', async () => {
  await render(false)
  expect(host.textContent).toContain('暂无可查看')
  expect(api.getDailyReport).not.toHaveBeenCalled()
})

it('keeps failed requests distinct from empty reports and allows retry', async () => {
  api.getDailyReport.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce({ code: 200, data: report })
  await render(true)
  expect(host.textContent).toContain('日报读取失败')
  await act(async () => [...host.querySelectorAll('button')].find(b => b.textContent === '重新加载')!.click())
  expect(host.textContent).toContain('133,000')
})
