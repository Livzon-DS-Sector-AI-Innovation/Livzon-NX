import { once } from 'node:events'
import { createServer } from 'node:http'
import { NextRequest } from 'next/server'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import { POST as callback } from './callback/route'
import { POST as localLogin } from './local-login/route'
import { POST as logout } from './logout/session/route'

const loginRoutes = [['local-login', localLogin], ['callback', callback]] as const
const submittedTarget = '/quality/./capas?task=a%2Fb#details'
const retryTarget = '/quality/capas?task=a%2Fb#details'

beforeEach(() => {
  vi.stubEnv('NODE_ENV', 'production')
  vi.stubEnv('API_BASE_URL', 'http://trusted.test:8000')
  vi.stubEnv('LOCAL_LOGIN_MODE', 'enabled')
  vi.spyOn(console, 'error').mockImplementation(() => {})
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
  vi.restoreAllMocks()
})

it.each(loginRoutes)(
  '%s sends the password only once and disallows upstream redirects',
  async (path, handler) => {
    const fetchMock = vi.fn().mockRejectedValue(new Error('connection failed'))
    vi.stubGlobal('fetch', fetchMock)
    const request = new NextRequest(`https://factory.test/auth/${path}`, {
      method: 'POST',
      headers: { origin: 'https://factory.test' },
      body: new URLSearchParams({ username: 'audit-user', password: 'synthetic-password', next: submittedTarget }),
    })
    const response = await handler(request)
    expect(response.status).toBe(303)
    const location = new URL(response.headers.get('location')!)
    expect(location.searchParams.get('error')).toBe('local_login_unavailable')
    expect(location.searchParams.get('next')).toBe(retryTarget)
    expect(response.headers.get('set-cookie')).toBeNull()
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(fetchMock).toHaveBeenCalledWith(
      'http://trusted.test:8000/api/v1/identity/auth/local/login',
      expect.objectContaining({ redirect: 'error', method: 'POST' }),
    )
  },
)

it.each(loginRoutes)('%s returns validated retry destinations and distinguishes upstream failures', async (path, handler) => {
  const cases = [
    [401, 'local_login_failed'],
    [403, 'local_login_forbidden'],
    [422, 'local_login_invalid'],
    [429, 'local_login_rate_limited'],
    [500, 'local_login_unavailable'],
    [503, 'local_login_unavailable'],
    [200, 'local_login_unavailable'],
  ] as const
  const fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)

  for (const [status, expectedError] of cases) {
    const backendResponse = new Response('invalid-json-with-private-details', { status })
    const readBody = vi.spyOn(backendResponse, 'json')
    fetchMock.mockClear().mockResolvedValueOnce(backendResponse)
    const response = await handler(new NextRequest(`https://factory.test/auth/${path}`, {
      method: 'POST', headers: { origin: 'https://factory.test' },
      body: new URLSearchParams({ username: 'audit-user', password: 'synthetic-password', next: submittedTarget }),
    }))

    expect(response.status).toBe(303)
    const location = new URL(response.headers.get('location')!)
    expect(location.origin + location.pathname).toBe('https://factory.test/login')
    expect(Object.fromEntries(location.searchParams)).toEqual({ error: expectedError, next: retryTarget })
    expect(response.headers.get('set-cookie')).toBeNull()
    expect(fetchMock).toHaveBeenCalledTimes(1)
    if (status !== 200) expect(readBody).not.toHaveBeenCalled()
  }
})

it.each(loginRoutes)('%s returns a retry response when a backend call stalls', async (path, handler) => {
  const timeout = new AbortController()
  const useTimeout = vi.spyOn(AbortSignal, 'timeout').mockReturnValue(timeout.signal)
  const fetchMock = vi.fn((_url: string, options: RequestInit) => {
    timeout.abort(new DOMException('expired', 'TimeoutError'))
    return Promise.reject(options.signal?.reason ?? new Error('missing abort signal'))
  })
  vi.stubGlobal('fetch', fetchMock)
  const response = await handler(new NextRequest(`https://factory.test/auth/${path}`, {
    method: 'POST', headers: { origin: 'https://factory.test' },
    body: new URLSearchParams({ username: 'audit-user', password: 'synthetic-password', next: submittedTarget }),
  }))
  const location = new URL(response.headers.get('location')!)
  expect(Object.fromEntries(location.searchParams)).toEqual({ error: 'local_login_unavailable', next: retryTarget })
  expect(response.headers.get('set-cookie')).toBeNull()
  expect(fetchMock).toHaveBeenCalledExactlyOnceWith(expect.any(String), expect.objectContaining({ signal: timeout.signal }))
  expect(useTimeout).toHaveBeenCalledExactlyOnceWith(10_000)
})

it.each(loginRoutes)(
  '%s rejects cross-origin login forms before forwarding credentials',
  async (path, handler) => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    const sourceHeaders: Record<string, string>[] = [
      { origin: 'https://attacker.test' },
      { origin: 'https://sibling.factory.test', 'sec-fetch-site': 'same-site' },
      { origin: 'null' },
      { 'sec-fetch-site': 'cross-site' },
      {},
    ]
    for (const headers of sourceHeaders) {
      const response = await handler(new NextRequest(`https://factory.test/auth/${path}`, {
        method: 'POST', headers,
        body: new URLSearchParams({ username: 'attacker', password: 'synthetic' }),
      }))
      expect(response.status).toBe(403)
      expect(response.headers.get('set-cookie')).toBeNull()
    }
    expect(fetchMock).not.toHaveBeenCalled()
  },
)

it.each(loginRoutes)(
  '%s establishes the same browser session and retains an authorized-path candidate',
  async (path, handler) => {
    const fetchMock = vi.fn().mockResolvedValue(Response.json({ data: { access_token: 'fixture-session' } }))
    vi.stubGlobal('fetch', fetchMock)
    const response = await handler(new NextRequest(`https://factory.test/auth/${path}`, {
      method: 'POST',
      headers: { origin: 'https://factory.test' },
      body: new URLSearchParams({ username: ' audit-user ', password: 'synthetic-password', next: '/quality?tab=list' }),
    }))
    expect(response.status).toBe(303)
    expect(response.headers.get('location')).toBe('https://factory.test/login/complete?next=%2Fquality%3Ftab%3Dlist')
    const cookie = response.cookies.get('auth_token')
    expect(cookie).toMatchObject({
      value: 'fixture-session', httpOnly: true, sameSite: 'lax', secure: true, path: '/', maxAge: 86_400,
    })
    expect(fetchMock).toHaveBeenCalledExactlyOnceWith(
      'http://trusted.test:8000/api/v1/identity/auth/local/login',
      expect.objectContaining({
        method: 'POST', body: JSON.stringify({ username: 'audit-user', password: 'synthetic-password' }),
        cache: 'no-store', redirect: 'error',
      }),
    )
  },
)

it.each(loginRoutes)(
  '%s checks local login mode before contacting the backend',
  async (path, handler) => {
    vi.stubEnv('LOCAL_LOGIN_MODE', 'disabled')
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    const response = await handler(new NextRequest(`https://factory.test/auth/${path}`, {
      method: 'POST', headers: { origin: 'https://factory.test' },
      body: new URLSearchParams({ username: 'audit-user', password: 'synthetic-password', next: submittedTarget }),
    }))
    expect(response.status).toBe(303)
    const location = new URL(response.headers.get('location')!)
    expect(Object.fromEntries(location.searchParams)).toEqual({ error: 'local_login_forbidden', next: retryTarget })
    expect(response.headers.get('set-cookie')).toBeNull()
    expect(fetchMock).not.toHaveBeenCalled()
  },
)

it.each(loginRoutes)('%s handles incomplete or malformed forms without contacting the backend', async (path, handler) => {
  const fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  const cases = [
    [new URLSearchParams({ password: 'synthetic-password', next: submittedTarget }), 'missing_credentials', retryTarget],
    [new URLSearchParams({ username: 'audit-user', next: '/%2fauth/logout' }), 'missing_credentials', '/production'],
    ['malformed body', 'local_login_invalid', null],
  ] as const
  for (const [body, error, next] of cases) {
    const response = await handler(new NextRequest(`https://factory.test/auth/${path}`, {
      method: 'POST', headers: { origin: 'https://factory.test' }, body,
    }))
    const location = new URL(response.headers.get('location')!)
    expect(location.searchParams.get('error')).toBe(error)
    expect(location.searchParams.get('next')).toBe(next)
    expect(response.headers.get('set-cookie')).toBeNull()
  }
  expect(fetchMock).not.toHaveBeenCalled()
})

it('retries after maintenance, establishes a session and revokes it through the configured HTTP backend', async () => {
  const requests: Array<{ path?: string; method?: string; bearer?: string; payload: string }> = []
  let maintenance = true
  const backend = createServer((request, response) => {
    const chunks: Buffer[] = []
    request.on('data', (chunk: Buffer) => chunks.push(chunk))
    request.on('end', () => {
      requests.push({
        path: request.url, method: request.method,
        bearer: request.headers.authorization, payload: Buffer.concat(chunks).toString(),
      })
      if (request.url === '/api/v1/identity/auth/local/login') {
        if (maintenance) {
          response.writeHead(503, { 'Content-Type': 'application/json', 'X-Dazah-Maintenance': '1', 'Retry-After': '15' })
          response.end(JSON.stringify({ detail: 'synthetic-backend-detail' }))
        } else {
          response.writeHead(200, { 'Content-Type': 'application/json' })
          response.end(JSON.stringify({ data: { access_token: 'sample-session' } }))
        }
      } else {
        response.writeHead(204).end()
      }
    })
  })
  backend.listen(0, '127.0.0.1')
  await once(backend, 'listening')
  try {
    const address = backend.address()
    if (!address || typeof address === 'string') throw new Error('Expected a loopback TCP listener')
    vi.stubEnv('API_BASE_URL', `http://127.0.0.1:${address.port}`)

    for (const [path, handler] of loginRoutes) {
      const credentials = { username: 'audit-user', password: 'synthetic-password' }
      maintenance = true
      const unavailable = await handler(new NextRequest(`https://factory.test/auth/${path}`, {
        method: 'POST', headers: { origin: 'https://factory.test' },
        body: new URLSearchParams({ ...credentials, next: submittedTarget }),
      }))
      const retry = new URL(unavailable.headers.get('location')!)
      expect(unavailable.status).toBe(303)
      expect(unavailable.headers.get('set-cookie')).toBeNull()
      expect(Object.fromEntries(retry.searchParams)).toEqual({ error: 'local_login_unavailable', next: retryTarget })

      maintenance = false
      const login = await handler(new NextRequest(`https://factory.test/auth/${path}`, {
        method: 'POST', headers: { origin: 'https://factory.test' },
        body: new URLSearchParams({ ...credentials, next: retry.searchParams.get('next')! }),
      }))
      const completion = new URL(login.headers.get('location')!)
      expect(completion.origin + completion.pathname).toBe('https://factory.test/login/complete')
      expect(completion.searchParams.get('next')).toBe(retryTarget)
      const cookie = login.cookies.get('auth_token')
      expect(cookie?.value).toBe('sample-session')
      const signedOut = await logout(new NextRequest('https://factory.test/auth/logout/session', {
        method: 'POST', headers: { origin: 'https://factory.test', cookie: `auth_token=${cookie?.value}` },
      }))
      expect(signedOut.status).toBe(303)
      expect(signedOut.cookies.get('auth_token')?.maxAge).toBe(0)
    }

    const loginRequest = {
      path: '/api/v1/identity/auth/local/login', method: 'POST', bearer: undefined,
      payload: JSON.stringify({ username: 'audit-user', password: 'synthetic-password' }),
    }
    const logoutRequest = {
      path: '/api/v1/identity/auth/session/logout', method: 'POST',
      bearer: 'Bearer sample-session', payload: '',
    }
    expect(requests).toEqual([loginRequest, loginRequest, logoutRequest, loginRequest, loginRequest, logoutRequest])
  } finally {
    backend.closeAllConnections()
    await new Promise<void>((resolve, reject) => {
      backend.close(error => error ? reject(error) : resolve())
    })
  }
})

it('logout sends the bearer only once and retains the session on failure', async () => {
  const fetchMock = vi.fn().mockRejectedValue(new Error('connection failed'))
  vi.stubGlobal('fetch', fetchMock)
  const response = await logout(new NextRequest('https://factory.test/auth/logout/session', {
    method: 'POST', headers: { origin: 'https://factory.test', cookie: 'auth_token=synthetic' },
  }))
  expect(response.status).toBe(303)
  expect(response.headers.get('location')).toBe('https://factory.test/auth/logout?error=unconfirmed')
  expect(response.headers.get('set-cookie')).toBeNull()
  expect(fetchMock).toHaveBeenCalledTimes(1)
  expect(fetchMock).toHaveBeenCalledWith(
    'http://trusted.test:8000/api/v1/identity/auth/session/logout',
    expect.objectContaining({ redirect: 'error', headers: new Headers({ Authorization: 'Bearer synthetic' }) }),
  )
})
