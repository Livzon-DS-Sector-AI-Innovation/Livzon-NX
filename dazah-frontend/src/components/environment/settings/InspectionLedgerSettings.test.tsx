/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { InspectionLedgerSettings } from './InspectionLedgerSettings'

vi.mock('@/actions/environment-inspections', () => ({
  resolveEnvironmentInspectionLedger: vi.fn(),
  saveEnvironmentInspectionLedger: vi.fn(),
  syncEnvironmentInspectionLedger: vi.fn(),
  testEnvironmentInspectionLedger: vi.fn(),
}))

import {
  resolveEnvironmentInspectionLedger,
  saveEnvironmentInspectionLedger,
  syncEnvironmentInspectionLedger,
  testEnvironmentInspectionLedger,
} from '@/actions/environment-inspections'

let root: Root
let host: HTMLDivElement

beforeEach(() => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  vi.mocked(resolveEnvironmentInspectionLedger).mockReset()
  vi.mocked(saveEnvironmentInspectionLedger).mockReset()
  vi.mocked(syncEnvironmentInspectionLedger).mockReset()
  vi.mocked(testEnvironmentInspectionLedger).mockReset()
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

function json(data: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(data), { status }))
}

function button(label: string) {
  return [...host.querySelectorAll('button')].find((node) => node.textContent?.replace(/\s/g, '') === label)
}

async function flush() {
  await act(async () => { await Promise.resolve() })
  await act(async () => { await Promise.resolve() })
}

it('loads a bound ledger, then resolves, saves, and tests it', async () => {
  vi.mocked(resolveEnvironmentInspectionLedger).mockResolvedValue({
    ok: true,
    data: {
      app_token: 'app-new',
      table_id: 'missing',
      tables: [
        { table_id: 'tblA', table_name: '201二车间' },
        { table_id: 'tblB', table_name: '热动站' },
      ],
    },
  })
  vi.mocked(saveEnvironmentInspectionLedger).mockResolvedValue({
    ok: true,
    data: {
      app_token: 'app-new',
      tables: [{ table_id: 'tblA', tab_name: '201二车间' }],
      recipients: [],
      notify_time: '08:30',
      last_tested_at: null,
      last_test_status: 'success',
      last_test_error: '',
    },
  })
  vi.mocked(testEnvironmentInspectionLedger).mockResolvedValue({
    ok: true,
    data: { success: false, message: '字段读取失败' },
  })
  vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => {
    const url = String(input)
    if (url.includes('/settings/users')) {
      return json({ data: [
        { table_id: '', feishu_open_id: 'ou_2', display_name: '乙' },
        { table_id: '', feishu_open_id: '', display_name: '' },
      ] })
    }
    return json({
      data: {
        app_token: 'app',
        tables: [
          { table_id: 'tblA', tab_name: '201二车间' },
          { table_id: 'tblB', tab_name: '热动站' },
        ],
        recipients: [{ table_id: 'tblA', feishu_open_id: 'ou_1', display_name: '甲' }],
        notify_time: '08:30',
        last_test_status: 'failed',
        last_test_error: '上次失败',
      },
    })
  }))

  await act(async () => { root.render(<InspectionLedgerSettings />) })
  await flush()
  expect(host.textContent).toContain('绑定失败')
  expect(host.textContent).toContain('上次失败')
  expect(host.textContent).toContain('201二车间通知接收人')
  expect(host.textContent).toContain('输入姓名搜索，可多选')

  await act(async () => { button('解析')?.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
  await flush()
  expect(host.textContent).toContain('已解析 2 张表')

  await act(async () => { button('保存')?.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
  await flush()
  expect(host.textContent).toContain('已保存')
  expect(host.textContent).toContain('绑定正常')

  await act(async () => { button('测试绑定')?.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
  await flush()
  expect(host.textContent).toContain('字段读取失败')
  expect(saveEnvironmentInspectionLedger).toHaveBeenCalled()

  vi.mocked(syncEnvironmentInspectionLedger).mockResolvedValue({
    ok: true,
    data: { message: '已同步 2 张表' },
  })
  await act(async () => { button('同步到本地')?.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
  await flush()
  expect(host.textContent).toContain('已同步 2 张表')
})

it('shows load, resolve, save, and test failures', async () => {
  vi.mocked(resolveEnvironmentInspectionLedger).mockResolvedValue({
    ok: false,
    message: '解析失败',
    reference: 'ref',
  })
  vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => {
    const url = String(input)
    if (url.includes('/settings/users')) return json({ message: '通讯录不可用' }, 503)
    return Promise.reject(new Error('config down'))
  }))

  await act(async () => { root.render(<InspectionLedgerSettings />) })
  await flush()
  expect(host.textContent).toContain('通讯录不可用')
  expect(host.textContent).toContain('未测试')

  await act(async () => { button('解析')?.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
  await flush()
  expect(host.textContent).toContain('解析失败')

  vi.mocked(resolveEnvironmentInspectionLedger).mockResolvedValue({
    ok: true,
    data: { app_token: 'app', table_id: null, tables: [] },
  })
  await act(async () => { button('解析')?.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
  await flush()
  expect(host.textContent).toContain('链接里没有子表')

  vi.mocked(saveEnvironmentInspectionLedger).mockResolvedValue({
    ok: false,
    message: '保存失败',
    reference: 'ref',
  })
  await act(async () => { button('保存')?.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
  await flush()
  expect(host.textContent).toContain('保存失败')

  vi.mocked(testEnvironmentInspectionLedger).mockResolvedValue({
    ok: false,
    message: '测试失败',
    reference: 'ref',
  })
  await act(async () => { button('测试绑定')?.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
  await flush()
  expect(host.textContent).toContain('测试失败')

  vi.mocked(syncEnvironmentInspectionLedger).mockResolvedValue({
    ok: false,
    message: '同步失败',
    reference: 'ref',
  })
  await act(async () => { button('同步到本地')?.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
  await flush()
  expect(host.textContent).toContain('同步失败')
})

it('reports a directory outage when the address book cannot be read', async () => {
  vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => {
    const url = String(input)
    if (url.includes('/settings/users')) return Promise.reject(new Error('offline'))
    return json({ data: { app_token: '', tables: [], last_test_status: '', last_test_error: '' } })
  }))
  await act(async () => { root.render(<InspectionLedgerSettings />) })
  await flush()
  expect(host.textContent).toContain('人员搜索失败')
})
