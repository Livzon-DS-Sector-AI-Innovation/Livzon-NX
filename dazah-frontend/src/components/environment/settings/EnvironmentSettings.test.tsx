/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { EnvironmentSettingsForm } from './EnvironmentSettingsForm'
import { EnvironmentSettingsTabs } from './EnvironmentSettingsTabs'
import { HazardLedgerSettings } from './HazardLedgerSettings'

vi.mock('@/actions/environment-settings', () => ({
  saveEnvironmentSettings: vi.fn(async () => '已保存'),
  startEnvironmentPull: vi.fn(async () => ({
    ok: true,
    progress: { status: 'success', done: 2, total: 2, message: '已拉取', error: '' },
  })),
}))
vi.mock('@/actions/environment-hazards', () => ({
  resolveEnvironmentHazardLedger: vi.fn(async () => ({
    ok: true,
    data: {
      app_token: 'app',
      table_id: 'tblDaily',
      tables: [
        { table_id: 'tblDaily', table_name: '每日' },
        { table_id: 'tblWeekly', table_name: '周例会' },
      ],
    },
  })),
  saveEnvironmentHazardLedger: vi.fn(async () => ({
    ok: true,
    data: { app_token: 'app', tables: [], last_tested_at: null, last_test_status: '', last_test_error: '' },
  })),
  testEnvironmentHazardLedger: vi.fn(async () => ({
    ok: true,
    data: { success: true, message: '绑定正常' },
  })),
  syncEnvironmentHazardLedger: vi.fn(async () => ({
    ok: true,
    data: { synced_tables: 1, failed: [], synced_at: null, message: '已同步到本地' },
  })),
}))

let root: Root
let host: HTMLDivElement

beforeEach(() => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

function json(data: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(data), { status }))
}

it('loads monitoring settings, saves them, and starts a pull', async () => {
  vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => {
    const url = String(input)
    if (url.endsWith('/settings/users')) {
      return json({ data: [{ feishu_open_id: 'ou_1', display_name: '施阳' }] })
    }
    if (url.endsWith('/settings/pull')) {
      return json({ data: { status: 'idle', done: 0, total: 0, message: '', error: '' } })
    }
    return json({
      data: {
        monitoring_base_url: 'https://monitor.example',
        monitoring_login: 'operator',
        monitoring_password_masked: '***',
        app_id: 'cli_app',
        app_secret_masked: '***',
        anomaly_ratio: 1.8,
        trend_points: 4,
        stations: [{ mn: 'MN1', name: '污水' }],
        recipients: [{ station_mn: 'MN1', feishu_open_id: 'ou_1' }],
      },
    })
  }))
  await act(async () => { root.render(<EnvironmentSettingsForm />) })
  await act(async () => { await Promise.resolve() })
  expect(host.textContent).toContain('监测平台地址')
  expect(host.textContent).toContain('正负 6 倍标准差')
  const save = [...host.querySelectorAll('button')].find((node) => node.textContent?.replace(/\s/g, '') === '保存')
  await act(async () => { save?.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
  await act(async () => { await Promise.resolve() })
  expect(host.textContent).toContain('已保存')
  const pull = [...host.querySelectorAll('button')].find((node) => node.textContent?.includes('拉取数据'))
  await act(async () => { pull?.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
  await act(async () => { await Promise.resolve() })
  expect(host.textContent).toContain('已拉取')
})

it('shows hazard binding status and saves the parsed tables', async () => {
  vi.stubGlobal('fetch', vi.fn(() => json({
    data: {
      app_token: 'app',
      tables: [{ table_id: 'tblDaily', tab_name: '每日' }],
      last_test_status: 'failed',
      last_test_error: '字段读取失败',
    },
  })))
  await act(async () => { root.render(<HazardLedgerSettings />) })
  await act(async () => { await Promise.resolve() })
  expect(host.textContent).toContain('绑定失败')
  expect(host.textContent).toContain('字段读取失败')
  const resolve = [...host.querySelectorAll('button')].find((node) => node.textContent?.replace(/\s/g, '') === '解析')
  await act(async () => { resolve?.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
  await act(async () => { await Promise.resolve() })
  expect(host.textContent).toContain('已解析 2 张表')
  const save = [...host.querySelectorAll('button')].find((node) => node.textContent?.replace(/\s/g, '') === '保存')
  await act(async () => { save?.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
  const test = [...host.querySelectorAll('button')].find((node) => node.textContent?.includes('测试绑定'))
  await act(async () => { test?.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
  await act(async () => { await Promise.resolve() })
  expect(host.textContent).toContain('绑定正常')
  const sync = [...host.querySelectorAll('button')].find((node) => node.textContent?.replace(/\s/g, '') === '同步到本地')
  await act(async () => { sync?.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
  await act(async () => { await Promise.resolve() })
  expect(host.textContent).toContain('已同步到本地')
})

it('shows both settings tabs', async () => {
  vi.stubGlobal('fetch', vi.fn(() => json({})))
  await act(async () => { root.render(<EnvironmentSettingsTabs />) })
  expect(host.textContent).toContain('环保设置')
  expect(host.textContent).toContain('自动监控')
  expect(host.textContent).toContain('环保隐患')
  expect(host.textContent).toContain('设施巡查')
})
