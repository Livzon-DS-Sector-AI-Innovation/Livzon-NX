import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import { readEnabledEquipmentWorkshops } from './equipment-workshop-registry'

const auth = vi.hoisted(() => ({ getAuthHeaders: vi.fn() }))
vi.mock('@/lib/auth', () => auth)

const active = { code: 'new-1', name: '新增车间', is_enabled: true }
const older = { code: '101-1', name: '旧车间', is_enabled: true }

beforeEach(() => {
  vi.stubEnv('API_BASE_URL', 'http://factory-api.test')
  auth.getAuthHeaders.mockResolvedValue({ Authorization: 'Bearer fixture-token', 'X-Dazah-Page-Path': '/equipment' })
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
})

it('honors a successful empty registry and does not follow upstream redirects', async () => {
  const request = vi.fn().mockResolvedValue(Response.json({ data: [] }))
  vi.stubGlobal('fetch', request)
  expect(await readEnabledEquipmentWorkshops()).toEqual({ status: 'ready', workshops: [] })
  expect(request).toHaveBeenCalledExactlyOnceWith('http://factory-api.test/api/v1/equipment/workshops', expect.objectContaining({
    cache: 'no-store', redirect: 'error', signal: expect.any(AbortSignal),
    headers: { Authorization: 'Bearer fixture-token', 'X-Dazah-Page-Path': '/equipment' },
  }))
})

it('reads a fresh snapshot after an unsuccessful response and excludes disabled workshops', async () => {
  const request = vi.fn()
    .mockResolvedValueOnce(new Response(null, { status: 503 }))
    .mockResolvedValueOnce(Response.json({ data: [{ ...older, is_enabled: false }, active] }))
  vi.stubGlobal('fetch', request)
  expect(await readEnabledEquipmentWorkshops()).toEqual({ status: 'unavailable' })
  expect(await readEnabledEquipmentWorkshops()).toEqual({ status: 'ready', workshops: [active] })
  expect(request).toHaveBeenCalledTimes(2)
})

it('keeps an earlier request result isolated from later navigations and identities', async () => {
  let finishOld!: (response: Response) => void
  const request = vi.fn()
    .mockReturnValueOnce(new Promise<Response>((resolve) => { finishOld = resolve }))
    .mockResolvedValueOnce(Response.json({ data: [active] }))
    .mockResolvedValueOnce(Response.json({ data: [] }))
  vi.stubGlobal('fetch', request)
  const earlier = readEnabledEquipmentWorkshops()
  await Promise.resolve()
  expect(await readEnabledEquipmentWorkshops()).toEqual({ status: 'ready', workshops: [active] })
  finishOld(Response.json({ data: [older] }))
  expect(await earlier).toEqual({ status: 'ready', workshops: [older] })
  auth.getAuthHeaders.mockResolvedValue({ Authorization: 'Bearer next-session' })
  expect(await readEnabledEquipmentWorkshops()).toEqual({ status: 'ready', workshops: [] })
  expect(request).toHaveBeenLastCalledWith(expect.any(String), expect.objectContaining({ headers: { Authorization: 'Bearer next-session' } }))
})

it.each([401, 403])('preserves authorization failures for the caller (%i)', async (status) => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status })))
  expect(await readEnabledEquipmentWorkshops()).toEqual({ status: 'denied', httpStatus: status })
})

it.each([null, {}, { data: [null] }, { data: [{ ...active, code: '../x' }] }, { data: [active, active] }])(
  'rejects malformed registry snapshots (%j)', async (payload) => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json(payload)))
    expect(await readEnabledEquipmentWorkshops()).toEqual({ status: 'unavailable' })
  },
)
