/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { App } from 'antd'
import { ProcurementContractLedgerSettings } from './ProcurementContractLedgerSettings'

vi.mock('@/actions/purchasing', () => ({
  testProcurementContractLedger: vi.fn(),
  saveProcurementContractLedger: vi.fn(),
  syncProcurementContractLedger: vi.fn(),
}))
vi.mock('@/lib/api/purchasing', () => ({
  fetchContractLedgerConfig: vi.fn(),
}))

import {
  saveProcurementContractLedger,
  syncProcurementContractLedger,
  testProcurementContractLedger,
} from '@/actions/purchasing'
import { fetchContractLedgerConfig } from '@/lib/api/purchasing'

let root: Root
let host: HTMLDivElement

beforeEach(() => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(() => {
  vi.useRealTimers()
  act(() => root.unmount())
  host.remove()
})

function button(label: string) {
  return [...host.querySelectorAll('button')].find(
    (node) => node.textContent?.replace(/\s/g, '') === label,
  )
}

async function flush() {
  await act(async () => {
    await Promise.resolve()
  })
}

const savedConfig = {
  id: 'cfg-1',
  source_url: 'https://example.feishu.cn/sheets/token',
  spreadsheet_title: '采购合同登记表',
  sheets: [{ sheet_id: 's1', sheet_name: '2024年至今', recognized: true, row_count: 12 }],
  last_test_status: 'success',
  last_test_error: '',
  last_tested_at: '2026-12-14T06:00:00Z',
  sync_status: 'idle',
  sync_error: '',
  sync_started_at: null,
  last_synced_at: '2026-12-14T06:10:00Z',
  synced_row_count: 12,
}

it('warns when the link is empty and then tests, saves, and starts a sync', async () => {
  vi.mocked(testProcurementContractLedger).mockResolvedValue({
    code: 200,
    message: 'ok',
    data: {
      spreadsheet_title: '采购合同登记表',
      sheets: [{ sheet_id: 's1', sheet_name: '2024年至今', recognized: true, row_count: 12 }],
    },
  })
  vi.mocked(saveProcurementContractLedger).mockResolvedValue({
    code: 200,
    message: 'ok',
    data: savedConfig,
  })
  vi.mocked(syncProcurementContractLedger).mockResolvedValue({
    code: 200,
    message: 'ok',
    data: { config: { ...savedConfig, sync_status: 'syncing' } },
  })

  await act(async () => {
    root.render(
      <App>
        <ProcurementContractLedgerSettings initialConfig={savedConfig} initialLoadFailed />
      </App>,
    )
  })
  expect(host.textContent).toContain('合同台账配置读取失败')
  expect(host.textContent).toContain('已同步 12 行')

  await act(async () => {
    button('测试连接')?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  })
  await flush()
  expect(host.textContent).toContain('2024年至今')
  expect(host.textContent).toContain('已识别')

  await act(async () => {
    button('保存')?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  })
  await flush()
  expect(host.textContent).toContain('表格：采购合同登记表')
  expect(host.textContent).toContain('已同步 12 行')

  await act(async () => {
    button('同步台账')?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  })
  await flush()
  expect(syncProcurementContractLedger).toHaveBeenCalled()
})

it('polls a running sync and reports success', async () => {
  vi.useFakeTimers()
  vi.mocked(fetchContractLedgerConfig).mockResolvedValue({
    code: 200,
    message: 'ok',
    data: { ...savedConfig, sync_status: 'success', synced_row_count: 20 },
  })
  await act(async () => {
    root.render(
      <App>
        <ProcurementContractLedgerSettings
          initialConfig={{ ...savedConfig, sync_status: 'syncing' }}
        />
      </App>,
    )
  })
  await act(async () => {
    await vi.advanceTimersByTimeAsync(2000)
  })
  expect(fetchContractLedgerConfig).toHaveBeenCalled()
  expect(host.textContent).toContain('已同步 20 行')
  vi.useRealTimers()
})

it('reports a failed poll and rejected ledger actions', async () => {
  vi.useFakeTimers()
  vi.mocked(fetchContractLedgerConfig).mockResolvedValue({
    code: 200,
    message: 'ok',
    data: { ...savedConfig, sync_status: 'error', sync_error: '飞书读取失败' },
  })
  await act(async () => {
    root.render(
      <App>
        <ProcurementContractLedgerSettings
          initialConfig={{ ...savedConfig, sync_status: 'syncing' }}
        />
      </App>,
    )
  })
  await act(async () => {
    await vi.advanceTimersByTimeAsync(2000)
  })
  expect(host.textContent).toContain('飞书读取失败')
  vi.useRealTimers()

  vi.mocked(testProcurementContractLedger).mockRejectedValue(new Error('test down'))
  vi.mocked(saveProcurementContractLedger).mockResolvedValue({
    code: 500,
    message: '保存失败',
    data: null,
  })
  vi.mocked(syncProcurementContractLedger).mockResolvedValue({
    code: 500,
    message: '同步失败',
    data: null,
  })
  await act(async () => {
    root.render(
      <App>
        <ProcurementContractLedgerSettings initialConfig={savedConfig} />
      </App>,
    )
  })
  await act(async () => {
    button('测试连接')?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  })
  await flush()
  await act(async () => {
    button('保存')?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  })
  await flush()
  await act(async () => {
    button('同步台账')?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  })
  await flush()
  vi.mocked(testProcurementContractLedger).mockResolvedValue({
    code: 500,
    message: '连接失败',
    data: null,
  })
  vi.mocked(syncProcurementContractLedger).mockRejectedValue(new Error('sync down'))
  const input = host.querySelector('input')
  await act(async () => {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set
    setter?.call(input, 'https://example.feishu.cn/sheets/other')
    input?.dispatchEvent(new Event('input', { bubbles: true }))
    input?.dispatchEvent(new Event('change', { bubbles: true }))
  })
  await act(async () => {
    button('测试连接')?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  })
  await flush()
  await act(async () => {
    button('同步台账')?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  })
  await flush()
  expect(syncProcurementContractLedger).toHaveBeenCalled()
})

it('warns when the ledger link is still empty', async () => {
  vi.mocked(testProcurementContractLedger).mockClear()
  vi.mocked(saveProcurementContractLedger).mockClear()
  await act(async () => {
    root.render(
      <App>
        <ProcurementContractLedgerSettings initialConfig={null} />
      </App>,
    )
  })
  await act(async () => {
    button('测试连接')?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    button('保存')?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    button('同步台账')?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  })
  expect(testProcurementContractLedger).not.toHaveBeenCalled()
  expect(saveProcurementContractLedger).not.toHaveBeenCalled()
})
