import { afterEach, expect, it, vi } from 'vitest'

vi.mock('@/lib/auth', () => ({
  getAuthHeaders: vi.fn(async () => ({ 'Content-Type': 'application/json' })),
}))
vi.mock('@/lib/server-api', () => ({
  serverApiUrl: (path: string) => `http://backend${path}`,
}))

import { resolveEnvironmentHazardLedger } from './environment-hazards'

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
