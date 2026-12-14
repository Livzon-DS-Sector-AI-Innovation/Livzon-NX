import { afterEach, expect, it, vi } from 'vitest'

vi.mock('@/lib/auth', () => ({
  getAuthHeaders: vi.fn(async () => ({ 'Content-Type': 'application/json' })),
}))
vi.mock('@/lib/server-api', () => ({
  serverApiUrl: (path: string) => `http://backend${path}`,
}))

import { backfillMonitoringDay } from './environment-monitoring'

afterEach(() => {
  vi.unstubAllGlobals()
})

it('backfills one station day with the monitoring page key', async () => {
  const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({
    data: { saved: 3 },
  }), { status: 200, headers: { 'Content-Type': 'application/json' } }))
  vi.stubGlobal('fetch', fetchMock)

  await expect(backfillMonitoringDay('MN 1', '2026-10-12')).resolves.toBe('已补录 3 条分钟数据')
  fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ message: '上游不可用' }), { status: 502 }))
  await expect(backfillMonitoringDay('MN1', '2026-10-13')).resolves.toBe('服务暂时不可用，请稍后重试')
  expect(fetchMock).toHaveBeenCalledWith(
    'http://backend/environment/monitoring/backfill?mn=MN+1&day=2026-10-12',
    expect.objectContaining({
      method: 'POST',
      headers: expect.objectContaining({ 'X-Dazah-Page-Key': 'environment:monitoring' }),
    }),
  )
})
