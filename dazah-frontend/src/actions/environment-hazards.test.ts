import { afterEach, expect, it, vi } from 'vitest'

vi.mock('@/lib/auth', () => ({
  getAuthHeaders: vi.fn(async () => ({ 'Content-Type': 'application/json' })),
}))
vi.mock('@/lib/server-api', () => ({
  serverApiUrl: (path: string) => `http://backend${path}`,
}))

import {
  createEnvironmentHazardRecord,
  resolveEnvironmentHazardLedger,
  saveEnvironmentHazardLedger,
  syncEnvironmentHazardLedger,
  testEnvironmentHazardLedger,
} from './environment-hazards'

afterEach(() => {
  vi.unstubAllGlobals()
})

it('resolves a hazard ledger with the settings page key', async () => {
  const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({
    data: {
      app_token: 'app',
      table_id: null,
      tables: [{ table_id: 'tblDaily', table_name: '每日' }],
    },
  }), { status: 200, headers: { 'Content-Type': 'application/json' } }))
  vi.stubGlobal('fetch', fetchMock)

  const result = await resolveEnvironmentHazardLedger('https://example.feishu.cn/base/abc')

  expect(result.ok).toBe(true)
  if (result.ok) expect(result.data.tables[0]?.table_id).toBe('tblDaily')
  expect(fetchMock).toHaveBeenCalledWith(
    'http://backend/environment/hazards/resolve',
    expect.objectContaining({
      method: 'POST',
      headers: expect.objectContaining({ 'X-Dazah-Page-Key': 'environment:settings' }),
    }),
  )
  const body = JSON.parse(String(fetchMock.mock.calls[0][1].body))
  expect(body.url).toBe('https://example.feishu.cn/base/abc')
})

it('keeps a table id as the name when the catalog omits one', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({
    data: { app_token: '', tables: [{ table_id: 'tblOnly' }, { skipped: true }] },
  }), { status: 200 })))
  const result = await resolveEnvironmentHazardLedger('https://example.feishu.cn/base/abc')
  expect(result.ok).toBe(true)
  if (result.ok) expect(result.data.tables).toEqual([{ table_id: 'tblOnly', table_name: 'tblOnly' }])
})

it('creates a hazard record with the hazard page key', async () => {
  const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({
    data: { record_id: 'rec9', number: 'HZ-2026120009' },
  }), { status: 200, headers: { 'Content-Type': 'application/json' } }))
  vi.stubGlobal('fetch', fetchMock)

  const result = await createEnvironmentHazardRecord({
    table_id: 'tblDaily',
    values: { 隐患内容: '孔洞未封堵' },
    people: { 责任人: ['ou_person_1'] },
    files: {},
  })

  expect(result.ok).toBe(true)
  if (result.ok) expect(result.data.number).toBe('HZ-2026120009')
  expect(fetchMock).toHaveBeenCalledWith(
    'http://backend/environment/hazards/records',
    expect.objectContaining({
      method: 'POST',
      headers: expect.objectContaining({ 'X-Dazah-Page-Key': 'environment:hazards' }),
    }),
  )
})

it('syncs a hazard ledger snapshot with the settings page key', async () => {
  const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({
    data: {
      synced_tables: 2,
      failed: ['tblMissing'],
      synced_at: '2026-12-14T04:00:00Z',
      message: '已同步',
    },
  }), { status: 200, headers: { 'Content-Type': 'application/json' } }))
  vi.stubGlobal('fetch', fetchMock)

  const result = await syncEnvironmentHazardLedger()

  expect(result.ok).toBe(true)
  if (result.ok) {
    expect(result.data.synced_tables).toBe(2)
    expect(result.data.failed).toEqual(['tblMissing'])
    expect(result.data.synced_at).toBe('2026-12-14T04:00:00Z')
  }
  expect(fetchMock).toHaveBeenCalledWith(
    'http://backend/environment/hazards/sync',
    expect.objectContaining({
      method: 'POST',
      headers: expect.objectContaining({ 'X-Dazah-Page-Key': 'environment:settings' }),
    }),
  )
})

it('saves and tests a hazard ledger, and hides a broken response', async () => {
  vi.stubGlobal('fetch', vi.fn()
    .mockResolvedValueOnce(new Response(JSON.stringify({
      data: { tables: [{ table_id: 'tbl', tab_name: '每日' }, { table_id: '' }] },
    }), { status: 200 }))
    .mockResolvedValueOnce(new Response(JSON.stringify({ data: { success: false, message: '字段读取失败' } }), { status: 200 }))
    .mockResolvedValueOnce(new Response('not-json', { status: 200 })))
  const saved = await saveEnvironmentHazardLedger({ app_token: 'app', tables: [] })
  expect(saved.ok).toBe(true)
  if (saved.ok) expect(saved.data.tables[0]?.tab_name).toBe('每日')
  const tested = await testEnvironmentHazardLedger()
  expect(tested.ok).toBe(true)
  if (tested.ok) expect(tested.data.success).toBe(false)
  const broken = await testEnvironmentHazardLedger()
  expect(broken.ok).toBe(false)
})
