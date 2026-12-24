import { afterEach, expect, it, vi } from 'vitest'

vi.mock('@/lib/auth', () => ({
  getAuthHeaders: vi.fn(async () => ({ 'Content-Type': 'application/json' })),
}))
vi.mock('@/lib/server-api', () => ({
  serverApiUrl: (path: string) => `http://backend${path}`,
}))

import {
  resolveEnvironmentInspectionLedger,
  saveEnvironmentInspectionLedger,
  syncEnvironmentInspectionLedger,
  testEnvironmentInspectionLedger,
} from './environment-inspections'

afterEach(() => {
  vi.unstubAllGlobals()
})

it('resolves an inspection ledger with the settings page key', async () => {
  const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({
    data: {
      app_token: 'app',
      table_id: 'tblA',
      tables: [{ table_id: 'tblA', table_name: '201二车间' }],
    },
  }), { status: 200, headers: { 'Content-Type': 'application/json' } }))
  vi.stubGlobal('fetch', fetchMock)

  const result = await resolveEnvironmentInspectionLedger('https://example.feishu.cn/base/abc')

  expect(result.ok).toBe(true)
  if (result.ok) expect(result.data.tables[0]?.table_name).toBe('201二车间')
  expect(fetchMock).toHaveBeenCalledWith(
    'http://backend/environment/inspections/resolve',
    expect.objectContaining({
      method: 'POST',
      headers: expect.objectContaining({ 'X-Dazah-Page-Key': 'environment:settings' }),
    }),
  )
})

it('saves the selected inspection tables', async () => {
  const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({
    data: {
      app_token: 'app',
      tables: [{ table_id: 'tblA', tab_name: '201二车间' }],
      last_tested_at: null,
      last_test_status: '',
      last_test_error: '',
    },
  }), { status: 200, headers: { 'Content-Type': 'application/json' } }))
  vi.stubGlobal('fetch', fetchMock)

  const result = await saveEnvironmentInspectionLedger({
    app_token: 'app',
    tables: [{ table_id: 'tblA', tab_name: '201二车间' }],
  })

  expect(result.ok).toBe(true)
  expect(fetchMock).toHaveBeenCalledWith(
    'http://backend/environment/inspections/config',
    expect.objectContaining({ method: 'PUT' }),
  )
})

it('keeps named recipients and reports a failed binding test', async () => {
  vi.stubGlobal('fetch', vi.fn()
    .mockResolvedValueOnce(new Response(JSON.stringify({
      data: {
        app_token: 'app',
        tables: [{ table_id: 'tblA', tab_name: '201二车间' }, { table_id: '' }, { skipped: true }],
        recipients: [
          { table_id: 'tblA', feishu_open_id: 'ou_1', display_name: '甲' },
          { table_id: 'tblA', feishu_open_id: 'ou_2' },
          { table_id: '', feishu_open_id: 'ou_3', display_name: '乙' },
          'nope',
        ],
        notify_time: 12,
      },
    }), { status: 200 }))
    .mockResolvedValueOnce(new Response(JSON.stringify({
      data: { success: false },
    }), { status: 200 }))
    .mockResolvedValueOnce(new Response('not-json', { status: 200 })))

  const saved = await saveEnvironmentInspectionLedger({
    app_token: 'app',
    tables: [{ table_id: 'tblA', tab_name: '201二车间' }],
  })
  expect(saved.ok).toBe(true)
  if (saved.ok) {
    expect(saved.data.recipients).toEqual([
      { table_id: 'tblA', feishu_open_id: 'ou_1', display_name: '甲' },
    ])
    expect(saved.data.notify_time).toBe('')
  }
  const tested = await testEnvironmentInspectionLedger()
  expect(tested.ok).toBe(true)
  if (tested.ok) expect(tested.data.success).toBe(false)
  const broken = await testEnvironmentInspectionLedger()
  expect(broken.ok).toBe(false)
})

it('syncs the inspection ledger and reports a failed sync', async () => {
  vi.stubGlobal('fetch', vi.fn()
    .mockResolvedValueOnce(new Response(JSON.stringify({
      data: { message: '已同步 2 张表' },
    }), { status: 200, headers: { 'Content-Type': 'application/json' } }))
    .mockResolvedValueOnce(new Response(JSON.stringify({
      data: { synced: 0 },
    }), { status: 200, headers: { 'Content-Type': 'application/json' } }))
    .mockResolvedValueOnce(new Response('not-json', { status: 502 })))

  const synced = await syncEnvironmentInspectionLedger()
  expect(synced.ok).toBe(true)
  if (synced.ok) expect(synced.data.message).toBe('已同步 2 张表')
  const blank = await syncEnvironmentInspectionLedger()
  expect(blank.ok).toBe(true)
  if (blank.ok) expect(blank.data.message).toBe('')
  const failed = await syncEnvironmentInspectionLedger()
  expect(failed.ok).toBe(false)
})
