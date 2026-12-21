import { afterEach, expect, it, vi } from 'vitest'
import { getYieldRecords, runYieldCommand } from './production-yield-cards'

vi.mock('@/lib/auth', () => ({ getAuthHeaders: async () => ({ Authorization: 'test' }) }))
vi.mock('@/lib/server-api', () => ({ getServerApiBaseUrl: () => 'http://backend.test' }))

const cmd = { revision: 'demo', request_id: 'request', batch: 'MV-26069/070', planned_at: '2026-06-12T10:00:00',
  expected_key: 'card', reason: '', action: 'resend' as const }
afterEach(() => vi.unstubAllGlobals())

it('复合批号编码并发送排产页面权限，拦截无效产品和无原因撤销', async () => {
  const request = vi.fn(async () => Response.json({ data: { rows: [], events: [] } }))
  vi.stubGlobal('fetch', request)
  expect((await getYieldRecords('LN')).ok).toBe(false)
  expect((await runYieldCommand('MV', { ...cmd, action: 'cancel' })).ok).toBe(false)
  expect(request).not.toHaveBeenCalled()
  expect((await getYieldRecords('MV', cmd.batch)).ok).toBe(true)
  expect(request).toHaveBeenCalledWith(expect.stringContaining('/MV/records?batch=MV-26069%2F070'),
    expect.objectContaining({ method: 'GET', headers: expect.objectContaining({ 'X-Dazah-Page-Key': 'production:plan:scheduling' }) }))
})

it.each(['resend', 'trial', 'remind', 'cancel', 'check'] as const)('只提交允许的 %s 字段', async action => {
  const request = vi.fn(async () => Response.json({ data: { ok: true, message: '完成' } }))
  vi.stubGlobal('fetch', request)
  const command = { ...cmd, action, reason: '核对', extra: 'unexpected' }
  expect(await runYieldCommand('MV', command)).toEqual({ ok: true, data: '完成' })
  expect(request).toHaveBeenCalledWith(expect.stringContaining('/MV/command'),
    expect.objectContaining({ method: 'POST', body: expect.not.stringContaining('unexpected') }))
})

it.each([403, 409, 200])('拒绝未授权、过期或未确认的操作 %s', async status => {
  vi.stubGlobal('fetch', async () => Response.json({ data: { ok: false, message: '未发送' } }, { status }))
  expect((await runYieldCommand('FA', cmd)).ok).toBe(false)
})
