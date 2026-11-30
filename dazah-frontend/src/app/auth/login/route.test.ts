import { NextRequest } from 'next/server'
import { afterEach, expect, it, vi } from 'vitest'

import { GET } from './route'

const destination = '/energy/entry?task=fixture&source=feishu'
const completion = `/login/complete?next=${encodeURIComponent(destination)}`

function loginRequest(next = completion) {
  const url = new URL('http://frontend.test/auth/login')
  url.searchParams.set('next', next)
  return new NextRequest(url, { headers: { 'x-forwarded-proto': 'https' } })
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
  vi.restoreAllMocks()
})

it.each([
  'https://accounts.feishu.cn/open-apis/authen/v1/authorize?state=fixture',
  'https://frontend.test/login?error=feishu_not_configured',
])('passes through the backend login redirect to %s', async (location) => {
  vi.stubEnv('API_BASE_URL', 'http://backend.test:8000')
  const stateCookie = 'oauth_state=fixture; Path=/api/v1/identity/auth; HttpOnly; Secure; SameSite=lax'
  const fetcher = vi.fn().mockResolvedValue(new Response(null, {
    status: 302,
    headers: { Location: location, 'Set-Cookie': stateCookie },
  }))
  vi.stubGlobal('fetch', fetcher)

  const response = await GET(loginRequest())

  expect(response.status).toBe(302)
  expect(response.headers.get('location')).toBe(location)
  expect(response.headers.getSetCookie()).toEqual([stateCookie])
  expect(response.headers.get('cache-control')).toBe('no-store')
  expect(fetcher).toHaveBeenCalledOnce()
  const [url, options] = fetcher.mock.calls[0]
  const upstream = new URL(url)
  expect(upstream.origin).toBe('http://backend.test:8000')
  expect(upstream.pathname).toBe('/api/v1/identity/auth/login')
  expect(upstream.searchParams.get('next')).toBe(completion)
  expect(options).toMatchObject({ redirect: 'manual', cache: 'no-store', headers: { 'X-Forwarded-Proto': 'https' } })
  expect(options.signal).toBeInstanceOf(AbortSignal)
})

it.each(['connection failure', 'timeout', 'upstream 503', 'missing location'])(
  'returns to the login page with the business destination on %s', async (failure) => {
    const fetcher = vi.fn().mockImplementation(async () => {
      if (failure === 'connection failure') throw new TypeError('synthetic network failure')
      if (failure === 'timeout') throw new DOMException('synthetic timeout', 'TimeoutError')
      if (failure === 'upstream 503') return new Response('internal diagnostics', { status: 503 })
      return new Response(null, { status: 302 })
    })
    vi.stubGlobal('fetch', fetcher)
    vi.spyOn(console, 'error').mockImplementation(() => {})

    const response = await GET(loginRequest())
    const location = new URL(response.headers.get('location') ?? '')

    expect(response.status).toBe(303)
    expect(location.origin).toBe('https://frontend.test')
    expect(location.pathname).toBe('/login')
    expect(location.searchParams.get('error')).toBe('feishu_service_unavailable')
    expect(location.searchParams.get('next')).toBe(destination)
    expect(response.headers.get('cache-control')).toBe('no-store')
    expect(response.headers.getSetCookie()).toEqual([])
    expect(fetcher).toHaveBeenCalledOnce()
  },
)

it.each(['/\\other.test', '/.//other.test', '/login/complete?next=%2Fauth%2Flogout'])(
  'uses the default retry destination for %s', async (next) => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('synthetic failure')))
    vi.spyOn(console, 'error').mockImplementation(() => {})

    const response = await GET(loginRequest(next))
    const location = new URL(response.headers.get('location') ?? '')

    expect(location.pathname).toBe('/login')
    expect(location.searchParams.get('next')).toBe('/production')
  },
)
