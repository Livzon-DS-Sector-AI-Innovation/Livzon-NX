/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'

vi.mock('@/components/shared/ThemedSeriesChart', () => ({
  default: () => <div>曲线</div>,
}))
import EnvironmentPage from './page'
import EnvironmentHazardsPage from './hazards/page'
import EnvironmentInspectionsPage from './inspections/page'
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
  await act(async () => { root.render(<EnvironmentInspectionsPage />) })
  expect(host.textContent).toContain('设施巡查')
  vi.stubGlobal('fetch', vi.fn(() => Promise.resolve(new Response(JSON.stringify({
    data: {
      monitoring: {
        status: 'ready',
        online_count: 2,
        station_count: 3,
        attention_count: 1,
        stations: [{
          mn: 'mn-1',
          name: '热动站',
          is_online: true,
          attention: true,
          factors: [{
            code: 'ZSa34013',
            name: '烟尘折算',
            unit: 'mg/m³',
            standard: '≤30',
            low: null,
            high: 30,
            points: [{ time: '12:00', value: 33, flag_label: '正常', over: true, percent: 110 }],
          }],
        }],
      },
      hazards: {
        status: 'ready',
        open_count: 1,
        major_count: 1,
        tabs: [
          {
            name: '全部',
            open_count: 1,
            major_count: 1,
            counts: { 未整改: 1, 整改中: 0, 延期整改: 0 },
            items: [{ tab: '事业部', date: '2026-12-12', workshop: '污水站', content: '围堰渗漏', level: '重大', progress: '未整改', owner: '张某' }],
          },
          {
            name: '每日',
            open_count: 0,
            major_count: 0,
            counts: { 未整改: 0, 整改中: 0, 延期整改: 0 },
            items: [],
          },
        ],
      },
      inspections: {
        status: 'unavailable',
        recorded_count: 0,
        workshop_count: 0,
        exception_count: 0,
        items: [],
      },
    },
  }), { status: 200 }))))
  await act(async () => { root.render(<EnvironmentPage />) })
  expect(host.textContent).toContain('今天要看的站点')
  expect(host.textContent).toContain('烟尘折算')
  expect(host.textContent).toContain('巡查记录暂时读不到')
  const detail = [...host.querySelectorAll('button')].find((node) => node.textContent === '查看明细')
  await act(async () => { detail?.click() })
  expect(document.body.textContent).toContain('33 mg/m³')
  const hazards = [...host.querySelectorAll('button')].find((node) => node.textContent === '隐患')
  await act(async () => { hazards?.click() })
  const daily = [...host.querySelectorAll('button')].find((node) => node.textContent === '每日')
  await act(async () => { daily?.click() })
  expect(host.textContent).toContain('没有未关闭隐患')
  act(() => root.unmount())
})

it('tells the home page when the inspection ledger is not synced', async () => {
  vi.stubGlobal('fetch', vi.fn(() => Promise.resolve(new Response(JSON.stringify({
    data: {
      monitoring: { status: 'empty', online_count: 0, station_count: 0, attention_count: 0, stations: [] },
      hazards: { status: 'empty', open_count: 0, major_count: 0, tabs: [] },
      inspections: {
        status: 'unsynced',
        recorded_count: 0,
        workshop_count: 0,
        exception_count: 0,
        items: [],
      },
    },
  }), { status: 200 }))))
  const host = document.createElement('div')
  const root = createRoot(host)
  await act(async () => { root.render(<EnvironmentPage />) })
  expect(host.textContent).toContain('巡查台账尚未同步')
  act(() => root.unmount())
})
