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
