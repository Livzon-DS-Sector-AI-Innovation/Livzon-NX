import { once } from 'node:events'
import { createServer } from 'node:http'
import { NextRequest } from 'next/server'
import { afterEach, expect, it, vi } from 'vitest'

import LoginCompletePage from '@/app/login/complete/page'
import { buildFeishuLoginHref } from '@/components/auth/LoginPanel'
import { getPostLoginPath } from '@/lib/menu-config'
import { GET } from './route'

const destination = '/energy/reports?task=fixture&source=feishu'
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

it('sends a normalized completion target before saving the OAuth state', async () => {
  const supplied = '/login/complete?next=%2Flogin%3Fsource%3Dfixture'
  const fetcher = vi.fn().mockResolvedValue(new Response(null, {
    status: 302, headers: { Location: 'https://accounts.feishu.cn/authorize?state=fixture' },
  }))
  vi.stubGlobal('fetch', fetcher)

  expect((await GET(loginRequest(supplied))).status).toBe(302)
  expect(new URL(fetcher.mock.calls[0][0]).searchParams.get('next'))
    .toBe('/login/complete?next=%2Fproduction')
})

it('keeps a direct business destination and its query and fragment', async () => {
  const target = '/quality/./capas?q=a%2Fb#details'
  const fetcher = vi.fn().mockResolvedValue(new Response(null, {
    status: 302, headers: { Location: 'https://accounts.feishu.cn/authorize?state=fixture' },
  }))
  vi.stubGlobal('fetch', fetcher)
  expect((await GET(loginRequest(target))).status).toBe(302)
  expect(new URL(fetcher.mock.calls[0][0]).searchParams.get('next'))
    .toBe('/quality/capas?q=a%2Fb#details')
})

it('carries a business link through the real HTTP handoff and applies permissions at completion', async () => {
  let upstreamNext: string | null = null
  const backend = createServer((request, response) => {
    const url = new URL(request.url ?? '/', 'http://backend.test')
    upstreamNext = url.searchParams.get('next')
    response.writeHead(302, {
      Location: 'https://accounts.feishu.cn/authorize?state=fixture',
      'Set-Cookie': 'feishu_oauth_state=fixture; Path=/api/v1/identity/auth; HttpOnly',
    }).end()
  })
  backend.listen(0, '127.0.0.1')
  await once(backend, 'listening')
  try {
    const address = backend.address()
    if (!address || typeof address === 'string') throw new Error('Expected a loopback TCP listener')
    vi.stubEnv('API_BASE_URL', `http://127.0.0.1:${address.port}`)
    const target = '/energy/reports?task=task-1&source=feishu#details'
    const request = new NextRequest(new URL(buildFeishuLoginHref(target), 'https://frontend.test'))
    const response = await GET(request)
    expect(response.status).toBe(302)
    expect(response.headers.get('set-cookie')).toContain('feishu_oauth_state=fixture')

    const completionUrl = new URL(upstreamNext ?? '/', 'https://frontend.test')
    expect(completionUrl.pathname).toBe('/login/complete')
    const page = await LoginCompletePage({
      searchParams: Promise.resolve({ next: completionUrl.searchParams.get('next') ?? undefined }),
    })
    const session: Parameters<typeof getPostLoginPath>[0] = {
      role: 'user',
      page_permissions: [{ page_key: 'energy:reports', module_code: 'energy', permissions: ['access', 'query'] }],
    }
    expect(getPostLoginPath(session, page.props.nextPath)).toBe(target)
    expect(getPostLoginPath({ role: 'user', page_permissions: [] }, page.props.nextPath)).toBe('/no-access')
  } finally {
    backend.closeAllConnections()
    await new Promise<void>((resolve, reject) => {
      backend.close(error => error ? reject(error) : resolve())
    })
  }
})
