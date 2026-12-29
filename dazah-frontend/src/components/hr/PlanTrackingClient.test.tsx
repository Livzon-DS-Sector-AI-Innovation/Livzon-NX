/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from 'antd'
import { expect, it, vi } from 'vitest'
import PlanTrackingClient from './PlanTrackingClient'
import PlanTrackingPage from '@/app/(dashboard)/hr/training/plan-tracking/page'

vi.mock('@/components/hr', () => ({ PlanTrackingClient: () => <PlanTrackingClient /> }))
vi.mock('@/actions/hr', () => ({}))
vi.mock('@/lib/api/client/hr', () => ({
  fetchPlanTrackingPeriod: async () => [true, true, false, null].map((is_completed, id) => ({ id, is_completed })),
}))

it('shows the training period totals without counting blank draft rows', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  try {
    await act(async () => root.render(<App><PlanTrackingPage /></App>))
    expect(host.querySelector('h1')?.textContent).toBe('培训计划跟踪')
    expect(host.querySelector('header p')?.textContent).toContain('APP11-SMP-HR-002-14')
    for (const text of ['本期跟踪项4', '已完成2', '未完成1', '未跟踪1']) {
      expect(host.textContent).toContain(text)
    }
  } finally {
    await act(async () => root.unmount())
    host.remove()
    vi.unstubAllGlobals()
  }
})
