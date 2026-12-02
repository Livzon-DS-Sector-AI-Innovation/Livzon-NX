import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import { getCurrentSession } from './auth'
import { IDENTITY_ME_PATH, readIdentitySession } from './identity-session'

const browser = vi.hoisted(() => ({ cookies: new Map<string, { value: string }>() }))
vi.mock('next/headers', () => ({
  cookies: async () => browser.cookies,
  headers: async () => new Headers({ 'X-Forwarded-For': '198.51.100.23' }),
}))

beforeEach(() => {
  vi.stubEnv('NODE_ENV', 'production')
  vi.stubEnv('API_BASE_URL', 'http://trusted.test:8000')
  browser.cookies.set('auth_token', { value: 'synthetic' })
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
  browser.cookies.clear()
})

it('skips the backend when no credential is present', async () => {
  const fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  browser.cookies.clear()
  expect(await getCurrentSession()).toEqual({ status: 'anonymous', user: null })
  expect(fetchMock).not.toHaveBeenCalled()
})

it('retains audit headers and makes a single bounded request even on a connection failure', async () => {
  const fetchMock = vi.fn().mockRejectedValue(new Error('fixture upstream detail'))
  vi.stubGlobal('fetch', fetchMock)

  expect(await getCurrentSession()).toEqual({ status: 'unavailable', user: null })
  expect(fetchMock).toHaveBeenCalledExactlyOnceWith('http://trusted.test:8000/api/v1/identity/me', expect.objectContaining({
    cache: 'no-store', redirect: 'error', signal: expect.any(AbortSignal),
    headers: expect.objectContaining({ Authorization: 'Bearer synthetic', 'X-Forwarded-For': '198.51.100.23' }),
  }))
})

it('uses the simulated credential and returns the next active session after the cookie changes', async () => {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(Response.json({ data: { role: 'user', name: '模拟用户' } }))
    .mockResolvedValueOnce(Response.json({ data: { role: 'admin', name: '管理员' } }))
  vi.stubGlobal('fetch', fetchMock)
  browser.cookies.set('impersonation_token', { value: 'fixture-switch' })

  expect(await getCurrentSession()).toMatchObject({ status: 'authenticated', user: { name: '模拟用户' } })
  browser.cookies.delete('impersonation_token')
  expect(await getCurrentSession()).toMatchObject({ status: 'authenticated', user: { name: '管理员' } })
  expect(fetchMock.mock.calls.map(([, options]) => options.headers.Authorization)).toEqual([
    'Bearer fixture-switch', 'Bearer synthetic',
  ])
})

it.each([401, 403, 429, 503])('distinguishes true expiry from a failed verification (%i)', async (status) => {
  const upstream = Response.json({ detail: 'fixture upstream detail' }, { status })
  const fetchMock = vi.fn().mockResolvedValue(upstream)
  vi.stubGlobal('fetch', fetchMock)

  expect(await readIdentitySession(IDENTITY_ME_PATH)).toEqual(status === 401
    ? { status: 'anonymous', user: null }
    : { status: 'unavailable', user: null, upstreamStatus: status })
})

it.each([
  null, { data: null }, { data: 'invalid' }, { data: { name: 'invalid' } },
  { data: { role: 'admin', roles: 'super_admin' } },
  { data: { role: 'user', page_permissions: {} } },
])('rejects an invalid identity envelope (%j)', async (payload) => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json(payload)))
  expect(await readIdentitySession(IDENTITY_ME_PATH)).toEqual({
    status: 'unavailable', user: null, upstreamStatus: 200,
  })
})
