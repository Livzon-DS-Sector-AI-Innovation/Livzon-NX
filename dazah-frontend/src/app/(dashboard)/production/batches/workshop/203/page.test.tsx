/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}))
vi.mock('echarts-for-react', () => ({
  default: () => <div data-testid="echarts" />,
}))

import Workshop203Page from './page'
import { useAuthStore } from '@/stores/auth'

const SUMMARY = {
  stages: { acidification: { count: 2 } },
  status_distribution: [{ status: 'in_progress', color: '#1890ff', count: 1 }],
  monthly_trend: [{ month: 7, output_kg: 100 }],
  rrt_pass_rates: [],
}

function jsonResponse(body: unknown) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'content-type': 'application/json' },
  })
}

function fetchMock(url: string) {
  if (url.includes('/fa/dashboard/summary')) {
    return Promise.resolve(jsonResponse({ code: 200, message: 'success', data: SUMMARY }))
  }
  if (url.includes('/fa/dashboard/yield-chain')) {
    return Promise.resolve(jsonResponse({ code: 200, message: 'success', data: { stages: [], summary: null } }))
  }
  if (url.includes('/fa/dashboard/golden-batches')) {
    return Promise.resolve(jsonResponse({ code: 200, message: 'success', data: { batches: [], scores: {} } }))
  }
  return Promise.resolve(jsonResponse({ code: 200, message: 'success', data: null }))
}

describe('Workshop203Page', () => {
  let root: ReturnType<typeof createRoot>
  let container: HTMLElement

  beforeEach(() => {
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
  })

  afterEach(() => {
    act(() => root.unmount())
    useAuthStore.getState().setUser(null)
    container?.remove()
  })

  it('renders the 203 workshop dashboard', async () => {
    useAuthStore.getState().setUser({ id: 'admin', name: '管理员', role: 'admin' })
    vi.stubGlobal('fetch', vi.fn(fetchMock))

    act(() => {
      root.render(<Workshop203Page />)
    })

    await act(async () => {
      await new Promise((r) => setTimeout(r, 80))
    })

    const text = container.textContent || ''
    expect(text).toContain('203')
    expect(text).toContain('苯丙氨酸')
    expect(text).toContain('仪表盘')
  })

  it('opens the original process cards for extraction-only users without requesting dashboard data', async () => {
    useAuthStore.getState().setUser({
      id: 'extraction', name: '提炼', role: 'user',
      page_permissions: [{
        page_key: 'production:batches:workshop-203', module_code: 'production',
        permissions: ['access', 'query'], source: 'user', data_scope: { scope_type: 'all' },
      }],
    })
    const fetcher = vi.fn(fetchMock)
    vi.stubGlobal('fetch', fetcher)
    await act(async () => root.render(<Workshop203Page />))
    const text = container.textContent || ''
    expect(text).toContain('酸化过滤')
    expect(text).not.toMatch(/仪表盘|发酵液放罐|批次追踪|母液中间体相关数据/)
    expect(fetcher.mock.calls.some(([url]) => url.includes('/fa/dashboard/'))).toBe(false)
  })
})
