import { afterEach, expect, it, vi } from 'vitest'
import { getProductionModel, setProductionModel } from './settings-production-model'

vi.mock('@/lib/auth', () => ({ getAuthHeaders: async () => ({ 'X-Test': 'present' }) }))
vi.mock('@/lib/server-api', () => ({ getServerApiBaseUrl: () => 'http://backend.test' }))
afterEach(() => vi.unstubAllGlobals())

it('reads and writes only the fixed production binding without caching or forwarding supplied fields', async () => {
  const data = { config_id: 'a', eligible_ids: ['a'], status: 'bound' }
  const request = vi.fn<(url: string, options: RequestInit) => Promise<Response>>()
    .mockImplementation(async () => Response.json(data))
  vi.stubGlobal('fetch', request)
  expect(await getProductionModel()).toEqual({ ok: true, data })
  const forged = { config_id: 'a', updated_at: 'revision', module: 'equipment', api_key: 'invalid' }
  expect(await setProductionModel(forged)).toEqual({ ok: true, data })
  expect((await setProductionModel({ config_id: null })).ok).toBe(true)
  for (const [url, options] of request.mock.calls) {
    expect(url).toBe('http://backend.test/api/v1/llm/configs/modules/production')
    expect(options.cache).toBe('no-store')
    expect(options.headers).toMatchObject({ 'X-Test': 'present' })
  }
  expect(request.mock.calls.map(([, opts]) => opts.method)).toEqual(['GET', 'PUT', 'PUT'])
  expect(request.mock.calls[1][1].body).toBe('{"config_id":"a","updated_at":"revision"}')
  expect(request.mock.calls[2][1].body).toBe('{"config_id":null}')
})

it.each([403,409,502])('omits upstream text for HTTP %s', async status => {
  vi.stubGlobal('fetch', async () => new Response('private', { status }))
  const result = await setProductionModel({ config_id: null })
  expect(result.ok).toBe(false)
  expect(JSON.stringify(result)).not.toContain('private')
})

it.each([
  { code: 200, data: [], message: 'success' },
  { status: 'bound', config_id: 'a', eligible_ids: null },
  { status: 'bound', config_id: 'a', eligible_ids: [] },
  { status: 'unbound', config_id: 'a', eligible_ids: ['a'] },
  { status: 'unknown', config_id: null, eligible_ids: [] },
])('rejects invalid binding responses for both reads and writes %#', async payload => {
  vi.stubGlobal('fetch', async () => Response.json({ ...payload, detail: 'private' }))
  for (const result of [await getProductionModel(), await setProductionModel({ config_id: null })]) {
    expect(result.ok).toBe(false)
    expect(JSON.stringify(result)).not.toContain('private')
  }
})

it.each(['unbound', 'blocked'])('only returns the documented fields for %s bindings', async status => {
  const data = { status, config_id: null, eligible_ids: [] }
  vi.stubGlobal('fetch', async () => Response.json({ ...data, detail: 'private' }))
  expect(await getProductionModel()).toEqual({ ok: true, data })
})
