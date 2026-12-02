import { NextRequest } from 'next/server'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import { POST } from './route'

const endpoint = 'https://factory.test/auth/logout/session'
const browserHeaders = { cookie: 'auth_token=fixture-token', origin: 'https://factory.test' }

beforeEach(() => vi.stubEnv('API_BASE_URL', 'http://backend.test'))
afterEach(() => {
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

it.each([200, 401])('clears the cookie on confirmed revocation or expiry (%i)', async (status) => {
  const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status }))
  vi.stubGlobal('fetch', fetchMock)
  const request = new NextRequest(endpoint, {
    method: 'POST', headers: { ...browserHeaders, 'x-forwarded-for': '198.51.100.8', 'user-agent': 'fixture-browser' },
  })
  const response = await POST(request)

  expect(fetchMock).toHaveBeenCalledExactlyOnceWith(
    'http://backend.test/api/v1/identity/auth/session/logout',
    expect.objectContaining({ method: 'POST', redirect: 'error', cache: 'no-store', signal: expect.any(AbortSignal) }),
  )
  const forwarded = fetchMock.mock.calls[0][1].headers as Headers
  expect(Object.fromEntries(forwarded)).toEqual({
    authorization: 'Bearer fixture-token', 'x-forwarded-for': '198.51.100.8', 'user-agent': 'fixture-browser',
  })
  expect(response.status).toBe(303)
  expect(response.headers.get('location')).toBe('https://factory.test/login')
  expect(response.headers.get('cache-control')).toBe('no-store')
  expect(response.cookies.get('auth_token')).toMatchObject({
    value: '', maxAge: 0, httpOnly: true, secure: true, sameSite: 'lax', path: '/',
  })
})

it.each([403, 503])('prompts for a retry and keeps the cookie when revocation is unconfirmed (%i)', async (status) => {
  const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status }))
  vi.stubGlobal('fetch', fetchMock)
  const response = await POST(new NextRequest(endpoint, { method: 'POST', headers: browserHeaders }))

  expect(response.status).toBe(303)
  expect(response.headers.get('location')).toBe('https://factory.test/auth/logout?error=unconfirmed')
  expect(response.headers.get('cache-control')).toBe('no-store')
  expect(response.headers.get('set-cookie')).toBeNull()
  expect(fetchMock).toHaveBeenCalledTimes(1)
})

it('uses the same retry page when the backend timeout elapses', async () => {
  const timeout = new AbortController()
  const useTimeout = vi.spyOn(AbortSignal, 'timeout').mockReturnValue(timeout.signal)
  const fetchMock = vi.fn((_url: string, options: RequestInit) => {
    timeout.abort(new DOMException('fixture timeout', 'TimeoutError'))
    return Promise.reject(options.signal?.reason)
  })
  vi.stubGlobal('fetch', fetchMock)
  const response = await POST(new NextRequest(endpoint, { method: 'POST', headers: browserHeaders }))
  expect(response.headers.get('location')).toBe('https://factory.test/auth/logout?error=unconfirmed')
  expect(response.headers.get('set-cookie')).toBeNull()
  expect(fetchMock).toHaveBeenCalledExactlyOnceWith(expect.any(String), expect.objectContaining({ signal: timeout.signal }))
  expect(useTimeout).toHaveBeenCalledExactlyOnceWith(10_000)
})

it.each([
  { origin: 'https://outside.test', 'sec-fetch-site': 'cross-site' },
  { origin: 'https://sibling.factory.test', 'sec-fetch-site': 'same-site' },
  { origin: 'null' },
  {},
])('rejects an untrusted submitter (%j) before revocation or impersonation recovery', async (source) => {
  const fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  const headers = new Headers({ cookie: 'auth_token=fixture-token; impersonation_token=fixture-switch' })
  for (const [name, value] of Object.entries(source)) {
    if (value) headers.set(name, value)
  }
  const response = await POST(new NextRequest(endpoint, { method: 'POST', headers }))
  expect(response.status).toBe(403)
  expect(response.headers.get('location')).toBeNull()
  expect(response.headers.get('set-cookie')).toBeNull()
  expect(fetchMock).not.toHaveBeenCalled()
})

it('hands impersonation back to recovery without revoking or clearing either credential', async () => {
  const fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  const response = await POST(new NextRequest(endpoint, {
    method: 'POST',
    headers: { ...browserHeaders, cookie: 'auth_token=fixture-token; impersonation_token=fixture-switch' },
  }))
  expect(response.status).toBe(303)
  expect(response.headers.get('location')).toBe('https://factory.test/auth/impersonation')
  expect(response.headers.get('set-cookie')).toBeNull()
  expect(fetchMock).not.toHaveBeenCalled()
})

it('accepts a same-origin referrer and finishes without calling the backend when the cookie is absent', async () => {
  const fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  const response = await POST(new NextRequest(endpoint, {
    method: 'POST', headers: { referer: 'https://factory.test/no-access' },
  }))
  expect(response.headers.get('location')).toBe('https://factory.test/login')
  expect(fetchMock).not.toHaveBeenCalled()
})
