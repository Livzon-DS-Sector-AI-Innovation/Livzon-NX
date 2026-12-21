import { afterEach, expect, it, vi } from 'vitest'
import { getYieldGroup, saveYieldGroup } from './production-yield-group'

vi.mock('@/lib/auth', () => ({ getAuthHeaders: async () => ({ Authorization: 'test' }) }))
vi.mock('@/lib/server-api', () => ({ getServerApiBaseUrl: () => 'http://backend.test' }))

const config = { chat_id: 'oc_example', default_time: '23:30', push_time: '14:00', revision: null, app_id: 'cli_demo' }
afterEach(() => vi.unstubAllGlobals())

it.each(['DR', 'TY', 'FA', 'LV', 'MV', 'MC'])('%s 按产品读取和保存，传递排产页面身份并清理空白', async (product) => {
  const data = { ...config, app_ready: true, updated_by_name: '甲班', updated_at: '2026-12-21T01:15:00Z' }
  const request = vi.fn(async () => Response.json({ data }))
  vi.stubGlobal('fetch', request)
  expect(await getYieldGroup(product)).toEqual({ ok: true, data })
  expect(await saveYieldGroup(product, { ...data, chat_id: ' oc_example ' })).toEqual({ ok: true, data })
  expect(request).toHaveBeenLastCalledWith('http://backend.test/api/v1/production/feishu/schedule/yield-group/' + product,
    expect.objectContaining({ method: 'PUT', body: JSON.stringify(config), cache: 'no-store',
      headers: expect.objectContaining({ 'X-Dazah-Page-Key': 'production:plan:scheduling' }) }))
})

it('暂停推送不解除绑定，隔离与生效状态回显时不返回凭据', async () => {
  const status = { ...config, app_ready: true, auto_send: false, connected: true, development: true,
    allowed: true, active_count: 1, active_batches: ['FA-TEST'], default_batches: [] }
  const request = vi.fn(async () => Response.json({ data: { ...status, app_secret: 'unexpected' } }))
  vi.stubGlobal('fetch', request)
  expect(await saveYieldGroup('FA', { ...config, auto_send: false })).toEqual({ ok: true, data: status })
  expect(request).toHaveBeenCalledWith(expect.any(String), expect.objectContaining({
    body: expect.stringContaining('"auto_send":false'),
  }))
  expect(await getYieldGroup('FA')).toEqual({ ok: true, data: status })
})

it('允许清空推送时间，非法推送时间不发送请求', async () => {
  const body = { ...config, default_time: null, push_time: null }
  const data = { ...body, app_ready: true }
  const request = vi.fn(async () => Response.json({ data }))
  vi.stubGlobal('fetch', request)
  for (const push_time of ['12:60', '24:01', '8:00', '']) {
    expect(await saveYieldGroup('FA', { ...body, push_time })).toMatchObject({ ok: false })
  }
  expect(request).not.toHaveBeenCalled()
  expect(await saveYieldGroup('FA', body)).toEqual({ ok: true, data })
  expect(request).toHaveBeenCalledWith(expect.any(String), expect.objectContaining({ body: JSON.stringify(body) }))
})

it('拒绝非法群号、非排产产品和缺少时刻的多拉菌素，保留并发冲突提示', async () => {
  const request = vi.fn(async () => new Response(null, { status: 409 }))
  vi.stubGlobal('fetch', request)
  expect(await getYieldGroup('../')).toMatchObject({ ok: false })
  for (const change of [{ default_time: null }, { default_time: '24:00' }, { chat_id: 'ou_example' }, { app_id: '' }, { app_id: 'bad' }]) {
    expect(await saveYieldGroup('DR', { ...config, ...change })).toMatchObject({ ok: false })
  }
  expect(request).not.toHaveBeenCalled()
  expect(await saveYieldGroup('DR', { ...config, chat_id: '', default_time: null }))
    .toEqual({ ok: false, message: '配置已变更，请重新打开核对' })
})

it('只向后端提交专用应用密钥，过滤返回数据中的凭据', async () => {
  const data = { ...config, app_ready: true }
  const request = vi.fn(async () => Response.json({ data: { ...data, app_secret: 'redacted' } }))
  vi.stubGlobal('fetch', request)
  expect(await saveYieldGroup('DR', { ...config, app_secret: ' mock-value ' })).toEqual({ ok: true, data })
  expect(request).toHaveBeenCalledWith(expect.any(String), expect.objectContaining({
    body: JSON.stringify({ ...config, app_secret: 'mock-value' }),
  }))
})
