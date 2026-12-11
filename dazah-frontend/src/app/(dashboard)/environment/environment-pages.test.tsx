/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import EnvironmentHazardsPage from './hazards/page'
import PollutionMonitoringPage from './monitoring/page'
import EnvironmentSettingsPage from './settings/page'

afterEach(() => {
  vi.unstubAllGlobals()
})

it('renders the hazard, monitoring, and settings pages', async () => {
  vi.stubGlobal('fetch', vi.fn(() => Promise.resolve(new Response(JSON.stringify({ data: [] }), { status: 200 }))))
  const host = document.createElement('div')
  const root = createRoot(host)
  await act(async () => { root.render(<EnvironmentHazardsPage />) })
  expect(host.textContent).toContain('环保隐患')
  await act(async () => { root.render(<PollutionMonitoringPage />) })
  expect(host.textContent).toContain('历史趋势')
  await act(async () => { root.render(<EnvironmentSettingsPage />) })
  expect(host.textContent).toContain('环保设置')
  act(() => root.unmount())
})
