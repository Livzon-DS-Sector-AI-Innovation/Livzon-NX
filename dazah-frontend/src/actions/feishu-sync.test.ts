import { afterEach, expect, it, vi } from 'vitest'
import { updateSource } from './feishu-sync'

vi.mock('@/lib/auth', () => ({ getAuthHeaders: async () => ({}) }))
vi.mock('@/lib/server-api', () => ({ getServerApiBaseUrl: () => 'http://mock' }))
afterEach(() => { vi.unstubAllGlobals() })

it('returns the archive decision for manual scheduling sync only', async () => {
  const message = '排产内容无变化，未重复存档'
  vi.stubGlobal('fetch', async () => Response.json({ code: 200, data: true, message }))
  expect(await updateSource('production:plan:scheduling', 'FA', 'run')).toEqual({ ok: true, message })
  expect((await updateSource('production:overview', 'MV', 'run')).message).toBe('同步完成')
})

it.each([
  ['production:overview', 'LV', 'production/feishu/sync-overview/LV/policy', 'production/feishu/sync-overview/LV/run'],
  ['production:plan:scheduling', 'FA', 'production/feishu/schedule/FA/policy', 'production/feishu/schedule/FA/run'],
  ['equipment:maintenance', '101-1', 'equipment/repair/sync-policy/101-1', 'equipment/repair/sync?workshop=101-1'],
  ['equipment:inspection', '103', 'equipment/inspection/feishu/sync-policy/103', 'equipment/inspection/feishu/sync?workshop=103'],
])('uses the same explicit grant for a policy and immediate sync on %s', async (page, code, policy, run) => {
  const request = vi.fn(async () => Response.json({ code: 200, data: { today: { rows: 1 } } }))
  vi.stubGlobal('fetch', request)
  expect((await updateSource(page, code, { enabled: false })).ok).toBe(true)
  expect((await updateSource(page, code, 'run')).ok).toBe(true)
  const headers = expect.objectContaining({ 'X-Dazah-Page-Key': page })
  expect(request).toHaveBeenCalledWith('http://mock/api/v1/' + policy, { method: 'PUT', headers, body: '{"enabled":false}' })
  expect(request).toHaveBeenCalledWith('http://mock/api/v1/' + run, { method: 'POST', headers, body: undefined })
})

it('rejects invalid scopes and surfaces partial mirror failures without provider details', async () => {
  const request = vi.fn()
    .mockResolvedValueOnce(Response.json({ code: 200, data: { today: { error: 'private' } } }))
    .mockResolvedValueOnce(Response.json({ code: 403 }, { status: 403 }))
    .mockResolvedValueOnce(Response.json({ code: 409 }, { status: 409 }))
    .mockRejectedValueOnce(new Error('private'))
  vi.stubGlobal('fetch', request)
  const page = 'equipment:inspection'
  expect((await updateSource('other', '101', 'run')).ok).toBe(false)
  expect((await updateSource(page, '../101', 'run')).ok).toBe(false)
  expect(request).not.toHaveBeenCalled()
  for (const reason of ['同步失败', '权限', '检查数据源', '未确认']) {
    const result = await updateSource(page, '101', 'run')
    expect(result.ok).toBe(false)
    expect(result.message).toContain(reason)
    expect(result.message).not.toContain('private')
  }
})
